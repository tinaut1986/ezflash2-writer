"""First erase/program test on an EZ-Flash II, in free space after the last loader item.

Steps: erase one 128 KiB block, check it reads FF, program 32 KiB of random data, check it, erase the
block again, check FF, then compare everything outside that block with a known-good backup image.

Usage: write_test.py backup_image.bin
"""
import os
import pathlib
import sys
import time
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from ezflash2.cart import EZCart, BLOCKS, MIB  # noqa: E402
from ezflash2.usbdev import EP_REPLY, EP_DATA_OUT  # noqa: E402
from ezflash2.backup import describe_diff  # noqa: E402

ERASE = 0x20000      # 128 KiB erase block
CHUNK = 0x8000       # 32 KiB program unit


def log(*a):
    print(time.strftime('%H:%M:%S'), *a, flush=True)


class Flasher:
    def __init__(self, cart):
        self.c = cart
        self.w = cart.w

    def w16(self, hw, value):
        self.w.cmd([0x19, hw & 0xFF, (hw >> 8) & 0xFF, hw >> 16, value & 0xFF, value >> 8], settle=0)

    def r16(self, hw):
        self.w.cmd([0x1A, hw & 0xFF, (hw >> 8) & 0xFF, hw >> 16], settle=0)
        r = bytes(self.w.dev.read(EP_REPLY, 64, timeout=1000))
        return r[0] | r[1] << 8

    def write_mode(self):
        self.c._reg(0xE2, 0x15FF)
        self.c._run(BLOCKS['cb4_amd_reset'])
        self.c._run(BLOCKS['cb4_amd_reset'])

    def read_mode(self):
        self.c._run(BLOCKS['cb4_amd_reset'])
        self.c._reg(0xE2, 0xD2FF)

    def erase_block(self, i, timeout=15.0):
        """Erase 128 KiB block i (both chips), as EZClient does. Returns seconds taken."""
        hw = i << 16
        for a, v in ((0xAAA, 0xAA), (0x554, 0x55), (0xAAA, 0x80), (0xAAA, 0xAA), (0x554, 0x55)):
            self.w16(a, v)
        self.w16(hw, 0x30)
        for a, v in ((0xAAB, 0xAA), (0x555, 0x55), (0xAAB, 0x80), (0xAAB, 0xAA), (0x555, 0x55)):
            self.w16(a, v)
        self.w16(hw + 1, 0x30)
        t = time.time()
        while time.time() - t < timeout:
            time.sleep(0.1)
            if self.r16(hw) == 0xFFFF and self.r16(hw + 1) == 0xFFFF:
                return time.time() - t
        raise IOError(f'erase of block {i:#x} did not finish in {timeout} s')

    def program(self, off, data):
        """Program 32 KiB at byte offset off (32 KiB aligned) with firmware mode 0x66."""
        assert off % CHUNK == 0 and len(data) == CHUNK
        hw = off // 2
        self.c._run(BLOCKS['cb4_amd_reset'])
        self.w.cmd([0x02, 0x00, (hw >> 8) & 0xFF, hw >> 16, 0x66])
        self.w.dev.write(EP_DATA_OUT, data, timeout=20000)
        time.sleep(0.05)


def main():
    ref = pathlib.Path(sys.argv[1]).read_bytes()
    with EZCart() as c:
        if not c.present:
            sys.exit('cart not detected; nothing done')
        items = c.items()
        end = max(it.offset + it.size for it in items)
        block = (end + ERASE - 1) // ERASE
        off = block * ERASE
        log(f'last item ends at {end:#x}; test block {block:#x} = {off:#x}-{off + ERASE - 1:#x}')
        # safety: block must be entirely after every item and inside the 32 MB cart
        assert all(it.offset + it.size <= off for it in items) and off + ERASE <= 32 * MIB
        before = c.read(off, ERASE)
        assert before == ref[off:off + ERASE], 'cart differs from the backup in the test block; stopping'
        log('test block matches the backup; contents are leftovers (FF ratio '
            f'{before.count(0xFF) / ERASE:.2f})')

        f = Flasher(c)
        f.write_mode()
        log(f'erase 1: {f.erase_block(block):.2f} s')
        f.read_mode()
        got = c.read(off, ERASE)
        log('after erase 1 all FF:', got == b'\xff' * ERASE, f'(FF ratio {got.count(0xFF) / ERASE:.4f})')
        if got != b'\xff' * ERASE:
            sys.exit('erase did not give FF; stopping before programming')

        pattern = os.urandom(CHUNK)
        f.write_mode()
        f.program(off, pattern)
        f.read_mode()
        got = c.read(off, ERASE)
        log('programmed 32 KiB matches:', got[:CHUNK] == pattern,
            '' if got[:CHUNK] == pattern else describe_diff(pattern, got[:CHUNK], off))
        log('rest of block still FF:', got[CHUNK:] == b'\xff' * (ERASE - CHUNK))

        f.write_mode()
        log(f'erase 2: {f.erase_block(block):.2f} s')
        f.read_mode()
        got = c.read(off, ERASE)
        log('after erase 2 all FF:', got == b'\xff' * ERASE)

        log('comparing the rest of the cart with the backup...')
        img = b''.join(c.read(o, MIB) for o in range(0, 32 * MIB, MIB))
        outside_a, outside_b = img[:off] == ref[:off], img[off + ERASE:] == ref[off + ERASE:]
        log('before the test block unchanged:', outside_a, '| after it unchanged:', outside_b)
        if not (outside_a and outside_b):
            log(describe_diff(ref[:off] + ref[off + ERASE:], img[:off] + img[off + ERASE:]))


if __name__ == '__main__':
    main()
