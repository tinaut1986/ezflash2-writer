"""EZ-Flash II (Power Star) cart access on top of usbdev.Writer: detect, page select, item list, SRAM.

The register unlock and the page/mode registers come from EZClient (static analysis). The flash is the AMD
command set on two chips side by side, one on the even halfword addresses and one on the odd ones: the
standard command cycles (AA at 0xAAA/0xAAB, 55 at 0x554/0x555, then the command) reach both.
No erase/program commands are sent here (flash.py does that).
"""
import time
import pathlib
from dataclasses import dataclass
from .usbdev import Writer, EP_REPLY, MIB
from .i18n import tr

# AMD command cycles for each of the two chips: (first unlock address, second unlock address)
CHIPS = ((0xAAA, 0x554), (0xAAB, 0x555))
# What the two chips answer in ID (autoselect) mode at device-ID words 0x0E/0x0F of each chip (halfword
# addresses 0x1C/0x1E for the even chip, 0x1D/0x1F for the odd one), as read on an EZ-Flash II.
EZ_FLASH_IDS = (0x2212, 0x2200, 0x2212, 0x2200)
PAGE = 32 * MIB
BLOCK = 32 * 1024  # loader list unit
WINDOW = 128 * 1024  # sequential reads wrap here (cart counter covers A1-A16 only)
# Where the size check compares page 0 with the other pages (64 bytes each): the loader, its list area, and
# spots spread over the 32 MiB.
SIZE_PROBES = (0, 0x40, 0x7FC0, 0x18000, 0x100000, 0x800000, 0x1000000, PAGE - 0x40)
HEADER_LOGO = bytes.fromhex('24ffae51699aa2213d84820a84e409ad11248b98c0817f21a352be199309ce20')


@dataclass
class Item:
    offset: int
    size: int
    title: str
    code: str
    last: bool
    header_ok: bool
    save_units: int = 0     # save space in 4 KiB units (0xBA, low byte as the EZLoader uses it)

    @property
    def is_gap(self):
        return self.code == 'FREE'      # a free gap item (see gaps.py)


def header_sig(w):
    """What is in the slot, from reading the first 256 bytes twice (reads only, safe for any cart):
    'none' when nothing answers (all 00 or all FF), None when the two reads differ (a cart going in, a bad
    contact), else the bytes themselves. The writer must be in a session (command 05)."""
    a = w.read(0, 0x100)
    if a != w.read(0, 0x100):
        return None
    if a.count(a[0]) == len(a) and a[0] in (0x00, 0xFF):
        return 'none'
    return a


def describe_header(h, again):
    """One line for the detection log: what the header at 0 holds and whether it reads right."""
    def text(b):
        return b.split(b'\0')[0].decode('ascii', 'replace')
    if len(h) < 0x100:
        return f'Detection: the header came incomplete: {len(h)} of 256 bytes ({h[:8].hex()}).'
    chk = (-sum(h[0xA0:0xBD]) - 0x19) & 0xFF
    return (f'Detection: header title "{text(h[0xA0:0xAC])}", code "{text(h[0xAC:0xB0])}", '
            f'maker "{text(h[0xB0:0xB2])}", logo {"ok" if h[4:4 + len(HEADER_LOGO)] == HEADER_LOGO else "BAD"}, '
            f'checksum {"ok" if chk == h[0xBD] else "BAD"}, 0x96 {"ok" if h[0xB2] == 0x96 else "BAD"}, '
            f'{"stable" if h == again else "UNSTABLE"}; first bytes {h[:8].hex()}.')


def parse_header(off, h):
    """Item from a 0xC0+ byte GBA header in the loader list, or None if there is no header."""
    if h[0xB2] != 0x96:
        return None
    size = (h[0xB8] | h[0xB9] << 8) * BLOCK
    title = h[0xA0:0xAC].split(b'\0')[0].decode('ascii', 'replace')
    code = h[0xAC:0xB0].split(b'\0')[0].decode('ascii', 'replace')
    chk = (-sum(h[0xA0:0xBD]) - 0x19) & 0xFF
    return Item(off, size, title, code, h[0xBE] != 0xCE or size == 0,
                h[4:4 + len(HEADER_LOGO)] == HEADER_LOGO and chk == h[0xBD], h[0xBA])


def walk(read_header, limit=256):
    out, off = [], 0
    for _ in range(limit):
        it = parse_header(off, read_header(off))
        if it is None:
            break
        out.append(it)
        if it.last:
            break
        off += it.size
    return out


def items_from_image(image):
    return walk(lambda off: image[off:off + 256] if off + 256 <= len(image) else bytes(256))


def size_name(n):
    """'256 Mbit', '512 Mbit', '1 Gbit' for a cart of n bytes."""
    mbit = n * 8 // MIB
    return f'{mbit // 1024} Gbit' if mbit >= 1024 and mbit % 1024 == 0 else f'{mbit} Mbit'


def count_pages(probe):
    """How many 32 MiB pages the cart has (1, 2 or 4), from probe(page) = what some spots of that page hold.

    The page register (0x09880000) of a smaller cart ignores the bits it has no flash for, so its pages show
    page 0 again: seen on a 256 Mbit cart, where all 4 pages show the EZLoader (docs/protocol.md). Page 1 like
    page 0: 256 Mbit; page 2 like page 0: 512 Mbit; neither: 1 Gbit. If page 0 does not read the same twice
    (a bad contact) the answer is 1: a cart taken for smaller than it is only loses the use of its end."""
    base = probe(0)
    if base != probe(0) or probe(1) == base:
        return 1
    return 2 if probe(2) == base else 4


def _bus(cart):
    from .flash import _Bus
    return _Bus(cart)


class EZCart:
    def __init__(self, writer=None):
        self.w = writer or Writer()
        self.page = None
        self.original = None
        self.driver = None          # ezflash2.drivers driver for a cart of another flash family
        self.flash_id = None        # EZClient's ID of the flash (chips.identify), when it was needed
        self.size = PAGE            # bytes of flash, from open(): 32, 64 or 128 MiB

    # --- low level ----------------------------------------------------------------
    def _write16(self, hw, value):
        """One bus write cycle at halfword address hw (command 0x19)."""
        self.w.cmd([0x19, hw & 0xFF, (hw >> 8) & 0xFF, hw >> 16, value & 0xFF, value >> 8], settle=0)

    def _read16(self, hw):
        """One bus read cycle at halfword address hw (command 0x1A, reply on EP 0x84)."""
        self.w.cmd([0x1A, hw & 0xFF, (hw >> 8) & 0xFF, hw >> 16], settle=0)
        r = bytes(self.w.dev.read(EP_REPLY, 64, timeout=1000))
        return r[0] | r[1] << 8

    def amd_reset(self):
        """Both flash chips back to reading the array (AMD: AA, 55, F0 with the unlock cycles, which also
        works in the middle of a command sequence)."""
        for a, _ in CHIPS:
            self._write16(a, 0xAA)
        for _, b in CHIPS:
            self._write16(b, 0x55)
        for a, _ in CHIPS:
            self._write16(a, 0xF0)

    def flash_ids(self):
        """The device-ID words of both chips (AMD autoselect: AA, 55, 90), then back to reading the array.
        Needs flash commands enabled (register 0x09C40000 = 0x15FF).

        Also keeps, for the detection log, each chip's manufacturer and device words (autoselect words 0
        and 1) in self.autoselect: {'even': (w0, w1, w0E, w0F), 'odd': (...)}."""
        ids = []
        self.autoselect = {}
        for name, (a, b), reads, extra in zip(('even', 'odd'), CHIPS, ((0x1C, 0x1E), (0x1D, 0x1F)),
                                              ((0x00, 0x02), (0x01, 0x03))):
            self._write16(a, 0xAA)
            self._write16(b, 0x55)
            self._write16(a, 0x90)
            got = [self._read16(r) for r in reads]
            self.autoselect[name] = tuple(self._read16(r) for r in extra) + tuple(got)
            ids += got
            self._write16(a, 0xF0)
        return tuple(ids)

    def _reg(self, hw_addr_hi, value):
        """Register write with the unlock sequence; hw_addr_hi = bits 16-23 of the halfword address."""
        for p in ([0x19, 0, 0, 0xFF, 0xFF, 0xD2], [0x19, 0, 0, 0x00, 0xFF, 0x15],
                  [0x19, 0, 0, 0x01, 0xFF, 0xD2], [0x19, 0, 0, 0x02, 0xFF, 0x15],
                  [0x19, 0, 0, hw_addr_hi, value & 0xFF, value >> 8],
                  [0x19, 0, 0, 0xFE, 0xFF, 0x15]):
            self.w.cmd(p, settle=0)

    # --- public -------------------------------------------------------------------
    def open(self):
        """_detect, letting go of the writer if it fails: no caller has the cart to close it yet, and on Linux
        a writer left claimed answers "busy" to this same app from then on."""
        try:
            return self._detect()
        except Exception:
            try:
                self.close()
            except Exception:  # noqa: BLE001  (the first error is the one to tell)
                pass
            raise

    def _detect(self):
        """Detect the cart (EZClient's sequence) and leave a session open with page 0 visible.
        Returns True if the cart answered like an EZ-Flash II.

        An original (retail) cart is recognised first from its header, only reading: the detection below
        writes to EZ-Flash registers whose addresses are in an original cart's EEPROM range. Then
        self.original holds its header info, nothing is written and the result is False. A header that
        does not look retail (a flash cart's loader, whatever its name) gets the detection, and if no
        EZ-Flash answers it is still taken for an original when it is a valid header."""
        from .original import identify     # (original imports this module)
        w = self.w
        self.diag = []
        w.cmd(b'\x05')
        h = w.read(0, 0x100)
        self.diag.append(describe_header(h, w.read(0, 0x100)))
        self.original = identify(w)
        if self.original:
            self.diag.append('Detection: original cart from its header (nothing written).')
            return False                    # the session stays open for the caller's reads
        self.diag.append('Detection: the header is not a retail game\'s, trying the EZ-Flash detection.')
        w.cmd(b'\x06')
        w.cmd(b'\x05')
        self._reg(0xC4, 0)                  # page 0
        self._reg(0xE2, 0x15FF)             # flash commands on
        ids = self.flash_ids()
        present = ids == EZ_FLASH_IDS
        if not present:
            present = self.other_family()
        self._reg(0xE2, 0xD2FF)             # flash commands off
        hexs = lambda ws: ' '.join(f'{x:04X}' for x in ws)
        self.diag.append(f'Detection: flash IDs {hexs(ids)} (an EZ-Flash II answers {hexs(EZ_FLASH_IDS)}); '
                         f'autoselect words 0, 1, 0E, 0F: even chip {hexs(self.autoselect["even"])}, '
                         f'odd chip {hexs(self.autoselect["odd"])}; the array holds '
                         f'{hexs(int.from_bytes(h[i:i + 2], "little") for i in (0x38, 0x3A, 0x3C, 0x3E))} there.')
        w.cmd(b'\x06')
        w.cmd(b'\x05')
        self.select_page(0)
        after = w.read(0, 0x100)
        if after != h:
            self.diag.append('Detection: the header reads differently after the detection: '
                             + describe_header(after, after))
        if present:
            self.size = PAGE * count_pages(
                lambda page: b''.join(self.read(page * PAGE + o, 64) for o in SIZE_PROBES))
            self.select_page(0)
            self.diag.append(f'Detection: EZ-Flash II, {size_name(self.size)}'
                             + (f', flash family {self.driver.family} (ID {self.flash_id:08X}).' if self.driver
                                else '.'))
        else:
            self.original = identify(w, strict=False)   # an original that did not look retail enough
            self.diag.append('Detection: no EZ-Flash answered; '
                             + ('taken for an original cart.' if self.original else 'nothing recognised.'))
            if not self.original:
                self.write_path_check(h)
        return present

    def other_family(self):
        """With flash commands on: EZClient's own identification (chips.identify), for the carts whose flash
        is not the AMD pair. Sets self.driver if the ID belongs to a family the app can write. Only ID
        commands: nothing is erased or programmed. The chips are left reading their array."""
        from . import chips, drivers
        trace = []

        def r16(hw):
            v = self._read16(hw)
            trace.append(f'{hw:X}={v:04X}')
            return v
        self.flash_id = chips.identify(self._write16, r16)
        fam, desc = chips.family(self.flash_id)
        self.driver = drivers.for_id(self.flash_id, _bus(self))
        self.diag.append(f'Detection: EZClient identification: ID {self.flash_id:08X}'
                         + (f' = {fam} ({desc})' if fam else ' (unknown)')
                         + '; reads ' + ' '.join(trace) + '.')
        if self.driver:
            self.driver.reset()
        else:
            self.amd_reset()
            for hw in range(8):
                self._write16(hw, 0xFF)
            self.amd_reset()
        return self.driver is not None

    # The flash identification EZClient 3.26 runs on an Ezw-0 writer (0x423830 and the routines after it),
    # in its order, recorded through the cart simulator. Only ID commands (Intel FF/90, AMD AA-55-90/F0):
    # nothing is erased or programmed. Each step is (writes, reads); its reads tell the cart families apart.
    EZCLIENT_ID_STEPS = (
        ([(4, 0xFF), (5, 0xFF), (6, 0xFF), (7, 0xFF), (4, 0x90)], [4]),
        ([(5, 0x90)], [5]), ([(6, 0x90)], [6]), ([(7, 0x90)], [7]),
        ([(0, 0xFF), (0x1000, 0xFF), (0x2000, 0xFF), (0x3000, 0xFF),
          (0, 0x90), (0x1000, 0x90), (0x802000, 0x90), (0x803000, 0x90)], [0, 0x1000, 0x802000, 0x803000]),
        ([(0, 0xFF), (1, 0xFF), (0, 0x90)], [0, 2]),
        ([(1, 0x90)], [1, 3]),
        ([(0x555, 0xAA), (0x2AA, 0x55), (0x555, 0x90)], [0xF]),
        ([(0x800555, 0xAA), (0x8002AA, 0x55), (0x800555, 0x90)], [0x800001]),
        ([(0xAAA, 0xAA), (0x554, 0x55), (0xAAA, 0xF0), (0xAAB, 0xAA), (0x555, 0x55), (0xAAB, 0xF0),
          (0xAAA, 0xAA), (0x554, 0x55), (0xAAA, 0x90)], [0x1C, 0x1E]),
        ([(0xAAB, 0xAA), (0x555, 0x55), (0xAAB, 0x90)], [0x1D, 0x1F]),
    )

    def ezclient_id_probe(self):
        """For the detection log: EZClient's own flash identification, every read written down, so the
        cart family can be named from a user's log (and replayed on the simulator). Back to reading after."""
        self._reg(0xE2, 0x15FF)
        parts = []
        for writes, reads in self.EZCLIENT_ID_STEPS:
            for hw, v in writes:
                self._write16(hw, v)
            parts.append(' '.join(f'{hw:X}={self._read16(hw):04X}' for hw in reads))
        self.amd_reset()
        for hw in range(8):
            self._write16(hw, 0xFF)
        self.amd_reset()
        self._reg(0xE2, 0xD2FF)
        self.diag.append('Detection: EZClient ID probe: ' + '; '.join(parts) + '.')

    def cfi_check(self):
        """For the detection log: the CFI query (0x98 at word 0x55, no unlock cycles) that AMD and Intel
        flash both answer with "QRY" at words 0x10-0x12. With flash commands enabled; back to reading after
        (AMD F0, Intel FF). Tells whether the chips take any command at all."""
        self._reg(0xE2, 0x15FF)
        out = {}
        for name, base in (('even', 0), ('odd', 1)):
            self._write16(0xAA + base, 0x98)
            out[name] = bytes(self._read16(0x20 + base + 2 * k) & 0xFF for k in range(3))
            self._write16(base, 0xF0)
            self._write16(base, 0xFF)
        self.amd_reset()
        self._reg(0xE2, 0xD2FF)
        self.diag.append('Detection: CFI query (QRY = the chip takes commands): '
                         + ', '.join(f'{k} chip {v!r}' for k, v in out.items()) + '.')

    def write_path_check(self, h):
        """For the detection log, when no EZ-Flash answered but the header at 0 is an EZ-Flash loader's
        list item: do register writes reach the cart at all? Moves the ROM window (0x09880000, 32 KiB units)
        to where the list says the next item starts, reads the header there, and puts the window back.
        Only registers are written, never the flash. If the view does not move, the writes are lost (the
        writer's /WR pin, a bad contact) rather than the flash chips being of another kind."""
        self.cfi_check()
        self.ezclient_id_probe()
        it = parse_header(0, h)
        if it is None or it.last or not it.size or it.size % BLOCK:
            return
        w = self.w
        self._reg(0xC4, it.size >> 15)
        moved = w.read(0, 0x100)
        w.cmd(b'\x06')
        w.cmd(b'\x05')
        self.select_page(0)
        nxt = parse_header(0, moved)
        if moved == h:
            verdict = 'the view did NOT move: register writes do not reach the cart (check the writer\'s /WR pin)'
        elif nxt is not None:
            verdict = f'the view moved to the next item, "{nxt.title}" ({nxt.code}): register writes work'
        else:
            verdict = 'the view changed but shows no header there'
        self.diag.append(f'Detection: write check, ROM window set to {it.size >> 15:#x}: {verdict}.')

    def close(self):
        try:
            self.w.cmd(b'\x06')
        finally:
            self.w.release()

    def __enter__(self):
        self.present = self.open()
        return self

    def __exit__(self, *exc):
        self.close()

    def select_page(self, page):
        """Make 32 MB page `page` (0-3) visible at 0x08000000."""
        self._reg(0xC4, page * (PAGE >> 15))
        self._reg(0xE2, 0x15FF)
        if self.driver:
            self.driver.reset()
        else:
            self.amd_reset()
        self._reg(0xE2, 0xD2FF)
        self.page = page

    def read(self, off, n):
        """Read n bytes at absolute cart offset off (may cross pages).

        The writer always sends whole 64-byte packets, and WinUSB keeps what a short read leaves in a
        packet for the next read (its AUTO_FLUSH policy is off by default), which would shift that next
        read. So only whole, 64-byte aligned packets are ever read here; the caller gets its slice."""
        a = off // 64 * 64
        z = (off + n + 63) // 64 * 64
        if (a, z) != (off, off + n):
            return self._read(a, z - a)[off - a:off - a + n]
        return self._read(off, n)

    def _read(self, off, n):
        out = bytearray()
        while n:
            page, inner = divmod(off, PAGE)
            if page != self.page:
                self.select_page(page)
            if self.w.open_fw and inner % 64 == 0 and n >= 64:
                # our firmware sends the address again at each 128 KiB boundary by itself
                chunk = min(n - n % 64, PAGE - inner)
                out += self.w.read_counted(inner, chunk)
            else:
                # The EZ-Flash II address counter only increments A1-A16: a sequential read wraps at
                # every 128 KiB boundary. Each 128 KiB window needs its own address phase.
                chunk = min(n, WINDOW - inner % WINDOW)
                out += self.w.read(inner, chunk)
            off += chunk
            n -= chunk
        return bytes(out)

    # --- SRAM (saves) ----------------------------------------------------------------------
    SRAM_BYTES = 256 * 1024     # 2 Mbit; the window register wraps at 0x40 (x 4 KiB)

    def read_sram(self, progress=None):
        """Whole 256 KiB SRAM: 0x09C00000 = window start in 4 KiB units, then a 64 KiB byte read (cmd 0x03;
        with the open firmware 16 KiB counted reads, so progress(bytes so far) is called more often)."""
        out = bytearray()
        try:
            for start in range(0, self.SRAM_BYTES, 0x10000):
                self._reg(0xE0, start >> 12)
                if self.w.open_fw:
                    for a in range(0, 0x10000, 0x4000):
                        out += self.w.read_sram_counted(a, 0x4000)
                        if progress:
                            progress(len(out))
                else:
                    self.w.cmd([0x03, 0x00, 0x00])
                    out += bytes(self.w.dev.read(0x82, 0x10000, timeout=20000))
                    if progress:
                        progress(len(out))
        finally:
            self._reg(0xE0, 0)
        return bytes(out)

    def write_sram(self, offset, data, progress=None):
        """Write bytes to SRAM at `offset` (4 KiB aligned, length a multiple of 64), in 32 KiB pieces:
        window 0x09C00000 = piece offset / 4 KiB, command 04 00 00, data on EP 0x02. Verified by read-back.
        progress(done, total, phase) as the app's jobs use it."""
        if offset % 0x1000 or len(data) % 64 or offset + len(data) > self.SRAM_BYTES:
            raise ValueError('write_sram needs a 4 KiB aligned offset and a multiple of 64 bytes')
        # A bad contact can corrupt the window register write, and then the piece (and its read-back)
        # would go to another window. So: the whole SRAM is read first (twice), each window is checked
        # against it before writing, and the whole SRAM is compared at the end.
        S = self.SRAM_BYTES
        total = 3 * S + 3 * len(data)       # two reads before, check + write + verify per piece, one after
        tell = progress or (lambda *_: None)
        reading, writing, checking = tr('Leyendo la SRAM'), tr('Escribiendo la partida'), tr('Comprobando la SRAM')
        before = self.read_sram(lambda n: tell(n, total, reading))
        if before != self.read_sram(lambda n: tell(S + n, total, reading)):
            raise IOError('SRAM not read the same twice; nothing written')
        try:
            for o in range(0, len(data), 0x8000):
                piece = data[o:o + 0x8000]
                self._reg(0xE0, (offset + o) >> 12)
                if self.w.open_fw:
                    here = self.w.read_sram_counted(0, len(piece))
                    if here != before[offset + o:offset + o + len(piece)]:
                        raise IOError(f'SRAM window 0x{(offset + o) >> 12:02X} not selected; '
                                      f'nothing written from 0x{offset + o:05X}')
                self.w.cmd([0x04, 0x00, 0x00])
                self.w.dev.write(0x02, piece, timeout=20000)
                # Let the writer store the last packets first: with the paired EP2 buffers a command
                # can overtake the last one, and the open firmware then restarts the SRAM address
                # (seen on hardware: the read-back came out shifted and the next read too).
                time.sleep(0.02)
                if self.w.open_fw:
                    # counted read: the 03 stream would keep going and its leftover packets would be
                    # read back as the next piece
                    back = self.w.read_sram_counted(0, len(piece))
                else:
                    self.w.cmd([0x03, 0x00, 0x00])
                    back = bytes(self.w.dev.read(0x82, len(piece), timeout=20000))
                if back != piece:
                    raise IOError(f'SRAM verify failed at 0x{offset + o:05X}')
                tell(2 * S + 3 * (o + len(piece)), total, writing)
        finally:
            self._reg(0xE0, 0)
        expected = before[:offset] + bytes(data) + before[offset + len(data):]
        after = lambda n: tell(2 * S + 3 * len(data) + n, total, checking)   # noqa: E731
        if self.read_sram(after) != expected and self.read_sram(after) != expected:
            raise IOError('SRAM differs from what was expected after writing')

    def menu_names(self, count, table=0xFA00, end=0x10000):
        """EZLoader menu names (records 0x18 len text), one per game after the loader."""
        t = self.read(table, end - table)
        names, pos = [], 0
        while len(names) < count and pos + 2 <= len(t) and t[pos] == 0x18:
            names.append(t[pos + 2:pos + 2 + t[pos + 1]].decode('ascii', 'replace'))
            pos += 2 + t[pos + 1]
        return names

    def items(self, limit=256):
        """Walk the EZLoader list (see walk/parse_header)."""
        return walk(lambda off: self.read(off, 256), limit)
