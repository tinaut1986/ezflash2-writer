"""Probe: how long the open firmware holds the next command after programming one 64-byte packet.

Uses a free erase block after the last item (checked against a backup, restored at the end).
Usage: fw_wait_probe.py backup_folder
"""
import os
import pathlib
import sys
import time
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from ezflash2.cart import EZCart  # noqa: E402
from ezflash2.flash import ERASE, Flasher  # noqa: E402
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from fw_write_test import restore  # noqa: E402


def held(w):
    """Time until a command that waits for the flash (0x1F) is accepted."""
    t = time.time()
    w.cmd([0x1F], settle=0)
    w.dev.read(0x84, 64, timeout=1000)
    return time.time() - t


def main():
    ref = (pathlib.Path(sys.argv[1]) / 'cart.bin').read_bytes()
    with EZCart() as c:
        its = c.items()
        end = max(it.offset + it.size for it in its)
        blk = (end + 2 * ERASE - 1) // ERASE + 1          # leave one block of margin after the list
        off = blk * ERASE
        before = c.read(off, ERASE)
        if before != ref[off:off + ERASE]:
            sys.exit('block differs from the backup; nothing done')
        f = Flasher(c)
        f.write_mode()
        print('erase:', c.w.erase(blk, 1))
        cases = [('full random packet', os.urandom(64)),
                 ('mostly FF, 4 bytes', b'\x12\x34\x56\x78' + b'\xff' * 60),
                 ('mostly FF, high bytes only', b'\xff\x41' + b'\xff' * 62),
                 ('all FF', b'\xff' * 64)]
        for k, (name, data) in enumerate(cases):
            t0 = c.w.status()['flash_timeouts']
            f.program(off + 0x1000 * k, data)
            h = held(c.w)
            t1 = c.w.status()['flash_timeouts']
            f.read_mode()
            ok = c.read(off + 0x1000 * k, 64) == data
            f.write_mode()
            print(f'{name:28} next command after {h * 1000:7.1f} ms, timeouts +{t1 - t0}, data ok {ok}')
        print('restored:', restore(f, c, off, before))


if __name__ == '__main__':
    main()
