"""Flash erase/program on the EZ-Flash II (AMD command set, two chips). See docs/protocol.md.

Carts of the other flash families (cart.driver, set by EZCart.open from EZClient's identification) go through
ezflash2.drivers, which sends what EZClient sends for them. Their erase units are bigger than the 128 KiB
blocks the rest of the app works in (256 KiB, or a whole 16 MiB chip): erase_block keeps the rest of the
unit by reading it first and programming it back.

Every write is verified by reading back. Bit-only changes (1 -> 0) can be programmed without an erase.
"""
import time

from .usbdev import EP_REPLY, EP_DATA_OUT
from .i18n import tr

PAGE = 32 * 1024 * 1024     # what the GBA sees at once; bigger carts are written one page at a time

ERASE = 0x20000     # 128 KiB erase block
CHUNK = 0x8000      # 32 KiB program unit used by EZClient
PACKET = 64         # firmware programs one 64-byte write buffer per USB packet


class FlashError(Exception):
    pass


class _Bus:
    """What ezflash2.drivers needs from the cart: bus writes and reads, the command and data pipes."""

    def __init__(self, cart):
        self.c = cart

    def w16(self, hw, v):
        self.c._write16(hw, v)

    def r16(self, hw):
        return self.c._read16(hw)

    def cmd(self, b):
        self.c.w.cmd(b, settle=0)

    def data(self, b):
        self.c.w.dev.write(EP_DATA_OUT, b, timeout=30000)


class Flasher:
    def __init__(self, cart):
        self.c = cart
        self.w = cart.w
        self.drv = getattr(cart, 'driver', None)

    # bus helpers --------------------------------------------------------------------------------
    def _w16(self, hw, value):
        self.w.cmd([0x19, hw & 0xFF, (hw >> 8) & 0xFF, hw >> 16, value & 0xFF, value >> 8], settle=0)

    def _r16(self, hw):
        self.w.cmd([0x1A, hw & 0xFF, (hw >> 8) & 0xFF, hw >> 16], settle=0)
        r = bytes(self.w.dev.read(EP_REPLY, 64, timeout=1000))
        return r[0] | r[1] << 8

    def write_mode(self):
        self.c._reg(0xE2, 0x15FF)
        if self.drv:
            self.drv.reset()
            return
        self.c.amd_reset()
        self.c.amd_reset()

    def _window(self, off, n):
        """Make the page holding [off, off + n) the one the commands reach and return off inside it.

        Erase and program only carry an offset within 32 MiB (a block byte, a 24-bit halfword address). Past
        them EZClient moves the page register first: leave write mode, page register, write mode, AMD reset
        (its game-write loop; docs/protocol.md), which is select_page followed by write_mode."""
        _check_writable(self.c, off, n)
        page = off // PAGE
        if (off + n - 1) // PAGE != page:
            raise ValueError('a flash write cannot cross a 32 MiB page')
        if getattr(self.c, 'page', 0) != page:
            self.c.select_page(page)
            self.write_mode()
        return off % PAGE

    def read_mode(self):
        if self.drv:
            self.drv.reset()
        else:
            self.c.amd_reset()
        self.c._reg(0xE2, 0xD2FF)

    # operations (call write_mode() first, read_mode() before reading) ---------------------------
    def erase_block(self, block, timeout=15.0):
        """Erase 128 KiB block `block` on both chips; waits until it reads FFFF."""
        if self.drv:
            return self._erase_unit(block, timeout)
        local = self._window(block * ERASE, ERASE) // ERASE
        if self.w.open_fw:
            t = time.time()
            ok, _, _ = self.w.erase(local, 1, timeout_per_block=timeout)
            if not ok:
                raise FlashError(tr('El borrado del bloque {block} no terminó en {s} s.', block=f'0x{block:X}',
                                     s=f'{timeout:.0f}'))
            return time.time() - t
        hw = local << 16
        for a, v in ((0xAAA, 0xAA), (0x554, 0x55), (0xAAA, 0x80), (0xAAA, 0xAA), (0x554, 0x55)):
            self._w16(a, v)
        self._w16(hw, 0x30)
        for a, v in ((0xAAB, 0xAA), (0x555, 0x55), (0xAAB, 0x80), (0xAAB, 0xAA), (0x555, 0x55)):
            self._w16(a, v)
        self._w16(hw + 1, 0x30)
        t = time.time()
        while time.time() - t < timeout:
            time.sleep(0.1)
            if self._r16(hw) == 0xFFFF and self._r16(hw + 1) == 0xFFFF:
                return time.time() - t
        raise FlashError(tr('El borrado del bloque {block} no terminó en {s} s.', block=f'0x{block:X}',
                             s=f'{timeout:.0f}'))

    def program(self, off, data):
        """Program data (multiple of 64 bytes) at byte offset off (64-byte aligned), firmware mode 0x66."""
        if off % PACKET or len(data) % PACKET or not data:
            raise ValueError('program() needs 64-byte aligned offset and length')
        if self.drv:
            return self._program_drv(off, data)
        if off // PAGE != (off + len(data) - 1) // PAGE:      # one page at a time
            cut = (off // PAGE + 1) * PAGE
            self.program(off, data[:cut - off])
            self.program(cut, data[cut - off:])
            return
        off = self._window(off, len(data))
        if len(data) > PACKET and off % CHUNK and not self.w.open_fw:
            # multi-packet programs that did not start on a 32 KiB boundary hung the firmware
            raise ValueError('multi-packet program() must start on a 32 KiB boundary')
        hw = off // 2
        self.c.amd_reset()
        self.w.cmd([0x02, hw & 0xFF, (hw >> 8) & 0xFF, hw >> 16, 0x66])
        self.w.dev.write(EP_DATA_OUT, data, timeout=30000)
        if not self.w.open_fw:      # the open firmware finishes the last buffer before the next command
            time.sleep(0.02)


    # other flash families (ezflash2.drivers) ----------------------------------------------------
    def _erase_unit(self, block, timeout):
        """Erase the driver's erase unit holding 128 KiB block `block`; what else the unit holds is read
        first (twice, it must read the same) and programmed back."""
        t = time.time()
        off = block * ERASE
        local = self._window(off, ERASE)
        base = off - local
        start, size = self.drv.erase_span(local)
        keep = []
        self.read_mode()
        for a in range(base + start, base + start + size, 0x8000):
            if off <= a < off + ERASE:
                continue
            piece = self.c.read(a, 0x8000)
            if piece != b'\xff' * 0x8000:
                if piece != self.c.read(a, 0x8000):
                    raise FlashError(tr('La posición {off} no se lee igual dos veces; no se borra nada.',
                                        off=f'0x{a:07X}'))
                keep.append((a, piece))
        self._window(off, ERASE)
        self.write_mode()
        try:
            self.drv.erase(local)
        except Exception as e:
            raise FlashError(tr('El borrado del bloque {block} no terminó en {s} s.', block=f'0x{block:X}',
                                s=f'{timeout:.0f}')) from e
        for a, piece in keep:
            self._program_drv(a, piece)
        return time.time() - t

    def _program_drv(self, off, data):
        """Program through the driver, in its units (64 bytes; 1 KiB pages on ST; 32 KiB on EON) and at most
        32 KiB at a time like EZClient. A unit only partly covered is filled with what the flash holds now,
        so no cell is asked to go from 0 back to 1."""
        unit = self.drv.program_align
        a = off // unit * unit
        z = (off + len(data) + unit - 1) // unit * unit
        if (a, z) != (off, off + len(data)):
            self.read_mode()
            cur = bytearray(self.c.read(a, z - a))
            cur[off - a:off - a + len(data)] = data
            data, off = bytes(cur), a
            self.write_mode()
        step = max(unit, 0x8000)
        for o in range(0, len(data), step):
            piece = data[o:o + step]
            local = self._window(off + o, len(piece))
            try:
                self.drv.program(local, piece)
                self.drv.wait_ready()
            except Exception as e:
                raise FlashError(tr('La grabación en {addr} no terminó.', addr=f'0x{off + o:07X}')) from e


def cart_size(cart):
    """The cart's flash in bytes (cart.EZCart.size, found by reading when it is opened); 32 MiB if unknown."""
    return getattr(cart, 'size', None) or PAGE


def _check_writable(cart, off, n):
    """Past the end of a smaller cart the page register wraps round to page 0: such a write would land on the
    loader."""
    if off < 0 or off + n > cart_size(cart):
        raise FlashError(tr('La posición {off} queda fuera de la tarjeta ({size} MB).', off=f'0x{off:07X}',
                            size=cart_size(cart) // 2**20))


def back_to_page_0(cart):
    """Leave the window on page 0, as EZClient does after writing: the GBA starts the loader from there."""
    if getattr(cart, 'page', 0) not in (0, None):
        cart.select_page(0)


def rewrite_block(cart, block, new, expect_old=None):
    """Replace a whole 128 KiB erase block: erase it and program `new`, then verify.

    expect_old, if given, must match the block before anything is erased (guards against acting on a
    cart that is not in the state the caller planned for). 32 KiB chunks that are all FF are skipped.
    """
    if len(new) != ERASE:
        raise ValueError('rewrite_block needs exactly 128 KiB')
    _check_writable(cart, block * ERASE, ERASE)
    off = block * ERASE
    f = Flasher(cart)
    f.read_mode()
    old = cart.read(off, ERASE)
    if expect_old is not None and old != expect_old:
        raise FlashError(tr('El bloque {block} no tiene el contenido esperado; no se toca.', block=f'0x{block:X}'))
    if old == new:
        return 0
    erase_verified(cart, f, block)
    f.write_mode()
    for o in range(0, ERASE, CHUNK):
        part = new[o:o + CHUNK]
        if part != b'\xff' * CHUNK:
            f.program(off + o, part)
    f.read_mode()
    ok = cart.read(off, ERASE) == new
    back_to_page_0(cart)
    if not ok:
        raise FlashError(tr('El bloque {block} no coincide tras regrabarlo. Restaura desde la copia de seguridad.',
                             block=f'0x{block:X}'))
    return 1


ERASE_TRIES = 3


def erase_verified(cart, f, block, tries=ERASE_TRIES):
    """Erase a block and check that all of it reads FF. The chip says an erase is over once the first word
    reads FFFF; on a rare failure (seen on a real cart) part of the block is not erased: the erase is sent
    again, as the flash datasheets advise, up to `tries` times. Leaves the flash in read mode. Returns how
    many erases it took."""
    off = block * ERASE
    for n in range(tries):
        f.write_mode()
        f.erase_block(block)
        f.read_mode()
        got = cart.read(off, ERASE)
        if got == b'\xff' * ERASE:
            return n + 1
    bad = [i for i, x in enumerate(got) if x != 0xFF]
    raise FlashError(tr('El bloque {block} no ha quedado vacío tras borrarlo {n} veces ({bad} bytes sin borrar, el '
                        'primero en {first}).', block=f'0x{block:X}', n=tries, bad=len(bad),
                        first=f'0x{off + bad[0]:07X}'))


def check_bits_only(old, new):
    """True if new can be programmed over old without an erase (only 1 -> 0 changes)."""
    return all((o & n) == n for o, n in zip(old, new))
