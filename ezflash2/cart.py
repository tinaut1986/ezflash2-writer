"""EZ-Flash II (Power Star) cart access on top of usbdev.Writer: detect, page select, item list.

Sequences come from EZClient (static analysis) and Free EZ Tool's USB capture of it
(freezetool_blocks.json). Read-only: no erase/program commands are sent.
"""
import json
import time
import pathlib
from dataclasses import dataclass
from .usbdev import Writer, EP_REPLY, MIB
from .i18n import tr

BLOCKS = json.load(open(pathlib.Path(__file__).resolve().parent / 'freezetool_blocks.json'))['blocks']
PAGE = 32 * MIB
BLOCK = 32 * 1024  # loader list unit
WINDOW = 128 * 1024  # sequential reads wrap here (cart counter covers A1-A16 only)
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


class EZCart:
    def __init__(self, writer=None):
        self.w = writer or Writer()
        self.page = None
        self.original = None

    # --- low level ----------------------------------------------------------------
    def _run(self, block):
        out = []
        for p in block:
            self.w.cmd(p, settle=0)
            if p[0] == 0x1A:
                out.append(bytes(self.w.dev.read(EP_REPLY, 64, timeout=1000))[:2])
        return out

    def _reg(self, hw_addr_hi, value):
        """Register write with the unlock sequence; hw_addr_hi = bits 16-23 of the halfword address."""
        for p in ([0x19, 0, 0, 0xFF, 0xFF, 0xD2], [0x19, 0, 0, 0x00, 0xFF, 0x15],
                  [0x19, 0, 0, 0x01, 0xFF, 0xD2], [0x19, 0, 0, 0x02, 0xFF, 0x15],
                  [0x19, 0, 0, hw_addr_hi, value & 0xFF, value >> 8],
                  [0x19, 0, 0, 0xFE, 0xFF, 0x15]):
            self.w.cmd(p, settle=0)

    # --- public -------------------------------------------------------------------
    def open(self):
        """Detect the cart (EZClient's sequence) and leave a session open with page 0 visible.
        Returns True if the cart answered like an EZ-Flash II.

        An original (retail) cart is recognised first from its header, only reading: the detection below
        writes to EZ-Flash registers whose addresses are in an original cart's EEPROM range. Then
        self.original holds its header info, nothing is written and the result is False."""
        from .original import identify     # (original imports this module)
        w = self.w
        w.cmd(b'\x05')
        self.original = identify(w)
        if self.original:
            return False                    # the session stays open for the caller's reads
        w.cmd(b'\x06')
        w.cmd(b'\x05'); self._reg(0xC4, 0); self._reg(0xE2, 0x15FF); w.cmd(b'\x06')
        r = self._run(BLOCKS['cb2_detect'])
        present = [x.hex() for x in r[14:18]] == ['1222', '0022', '1222', '0022']
        self._reg(0xE2, 0xD2FF)
        w.cmd(b'\x05'); self._run(BLOCKS['cb3']); w.cmd(b'\x06')
        w.cmd(b'\x05')
        self.select_page(0)
        return present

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
        self._run(BLOCKS['cb4_amd_reset'])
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
