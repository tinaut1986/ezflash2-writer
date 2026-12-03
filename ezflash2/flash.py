"""Flash erase/program on the EZ-Flash II (AMD command set, two chips). See docs/protocol.md.

Every write is verified by reading back. Bit-only changes (1 -> 0) can be programmed without an erase.
"""
import time

from .usbdev import EP_REPLY, EP_DATA_OUT
from .i18n import tr

ERASE = 0x20000     # 128 KiB erase block
CHUNK = 0x8000      # 32 KiB program unit used by EZClient
# Writing is done only in the first 32 MiB (page 0) for now: on 512 Mbit / 1 Gbit carts the other pages are
# read (backups) but how EZClient writes there is not confirmed yet (issue #13).
WRITABLE = 32 * 1024 * 1024
PACKET = 64         # firmware programs one 64-byte write buffer per USB packet


class FlashError(Exception):
    pass


class Flasher:
    def __init__(self, cart):
        self.c = cart
        self.w = cart.w

    # bus helpers --------------------------------------------------------------------------------
    def _w16(self, hw, value):
        self.w.cmd([0x19, hw & 0xFF, (hw >> 8) & 0xFF, hw >> 16, value & 0xFF, value >> 8], settle=0)

    def _r16(self, hw):
        self.w.cmd([0x1A, hw & 0xFF, (hw >> 8) & 0xFF, hw >> 16], settle=0)
        r = bytes(self.w.dev.read(EP_REPLY, 64, timeout=1000))
        return r[0] | r[1] << 8

    def write_mode(self):
        if getattr(self.c, 'page', 0) not in (0, None):
            self.c.select_page(0)       # a read past 32 MiB moved the window: writes go to page 0 only
        self.c._reg(0xE2, 0x15FF)
        self.c.amd_reset()
        self.c.amd_reset()

    def read_mode(self):
        self.c.amd_reset()
        self.c._reg(0xE2, 0xD2FF)

    # operations (call write_mode() first, read_mode() before reading) ---------------------------
    def erase_block(self, block, timeout=15.0):
        """Erase 128 KiB block `block` on both chips; waits until it reads FFFF."""
        _check_writable(block * ERASE, ERASE)
        if self.w.open_fw:
            t = time.time()
            ok, _, _ = self.w.erase(block, 1, timeout_per_block=timeout)
            if not ok:
                raise FlashError(tr('El borrado del bloque {block} no terminó en {s} s.', block=f'0x{block:X}',
                                     s=f'{timeout:.0f}'))
            return time.time() - t
        hw = block << 16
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
        _check_writable(off, len(data))
        if len(data) > PACKET and off % CHUNK and not self.w.open_fw:
            # multi-packet programs that did not start on a 32 KiB boundary hung the firmware
            raise ValueError('multi-packet program() must start on a 32 KiB boundary')
        hw = off // 2
        self.c.amd_reset()
        self.w.cmd([0x02, hw & 0xFF, (hw >> 8) & 0xFF, hw >> 16, 0x66])
        self.w.dev.write(EP_DATA_OUT, data, timeout=30000)
        if not self.w.open_fw:      # the open firmware finishes the last buffer before the next command
            time.sleep(0.02)


def _check_writable(off, n):
    if off + n > WRITABLE:
        raise FlashError(tr('La app todavía no graba más allá de los primeros 32 MB de la tarjeta (posición {off}).',
                            off=f'0x{off:07X}'))


def rewrite_block(cart, block, new, expect_old=None):
    """Replace a whole 128 KiB erase block: erase it and program `new`, then verify.

    expect_old, if given, must match the block before anything is erased (guards against acting on a
    cart that is not in the state the caller planned for). 32 KiB chunks that are all FF are skipped.
    """
    if len(new) != ERASE:
        raise ValueError('rewrite_block needs exactly 128 KiB')
    _check_writable(block * ERASE, ERASE)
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
    if cart.read(off, ERASE) != new:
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
