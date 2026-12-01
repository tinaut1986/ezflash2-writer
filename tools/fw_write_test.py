"""Write test of the open firmware (issue #1) in free space; everything is put back at the end.

Flash: two 128 KiB blocks after the last loader item are checked against a backup, erased with one 0x32
command, programmed with random data (0x02 / 0x66, including a multi-packet program that does not start
on a 32 KiB boundary, which hung the original firmware), verified, then erased again and reprogrammed
with their original contents. SRAM: the last 4 KiB (after every save) is written, checked and restored.
At the end the whole cart and SRAM are compared with the backup.

Usage: fw_write_test.py backup_folder     (a folder written by the app's backup: cart.bin + sram.bin)
"""
import os
import pathlib
import sys
import time
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from ezflash2.cart import EZCart, BLOCKS, MIB  # noqa: E402
from ezflash2.flash import ERASE, CHUNK, Flasher  # noqa: E402
from ezflash2.usbdev import EP_DATA_OUT  # noqa: E402

SRAM_TEST = 0x3F000


def log(*a):
    print(time.strftime('%H:%M:%S'), *a, flush=True)


def first_diff(a, b):
    return next((i for i in range(min(len(a), len(b))) if a[i] != b[i]), None)


def program_raw(f, off, data):
    """0x02 / 0x66 without the 32 KiB alignment rule of Flasher.program."""
    hw = off // 2
    f.c._run(BLOCKS['cb4_amd_reset'])
    f.w.cmd([0x02, hw & 0xFF, (hw >> 8) & 0xFF, hw >> 16, 0x66])
    f.w.dev.write(EP_DATA_OUT, data, timeout=30000)
    time.sleep(0.02)


def restore(f, c, off, data):
    f.write_mode()
    ok, done, failed = f.w.erase(off // ERASE, len(data) // ERASE)
    if not ok:
        raise IOError(f'restore erase failed at block {failed:#x}')
    for o in range(0, len(data), CHUNK):
        part = data[o:o + CHUNK]
        if part != b'\xff' * CHUNK:
            f.program(off + o, part)
    f.read_mode()
    return c.read(off, len(data)) == data


def main():
    folder = pathlib.Path(sys.argv[1])
    ref, ref_sram = (folder / 'cart.bin').read_bytes(), (folder / 'sram.bin').read_bytes()
    with EZCart() as c:
        w = c.w
        if not w.open_fw:
            sys.exit(f'the writer runs {w.product!r}, not the open firmware; nothing done')
        if not c.present:
            sys.exit('cart not detected; nothing done')
        log('status:', w.status())
        items = c.items()
        end = max(it.offset + it.size for it in items)
        block = (end + ERASE - 1) // ERASE
        off, size = block * ERASE, 2 * ERASE
        assert all(it.offset + it.size <= off for it in items) and off + size <= 32 * MIB
        log(f'last item ends at {end:#x}; test blocks {block:#x}-{block + 1:#x} = {off:#x}-{off + size - 1:#x}')
        before = c.read(off, size)
        if before != ref[off:off + size]:
            sys.exit('the test blocks differ from the backup; nothing done')
        f = Flasher(c)

        # erase two blocks with one command
        f.write_mode()
        t = time.time()
        ok, done, failed = w.erase(block, 2)
        log(f'0x32 erase of 2 blocks: ok={ok} done={done} in {time.time() - t:.2f} s')
        f.read_mode()
        got = c.read(off, size)
        log('all FF after erase:', got == b'\xff' * size)
        if not ok or got != b'\xff' * size:
            log('restoring and stopping:', restore(f, c, off, before))
            sys.exit(1)

        # program: 3 x 32 KiB normally, then 1 KiB starting 0x100 into the last 32 KiB (unaligned)
        pattern = bytearray(os.urandom(size))
        f.write_mode()
        t = time.time()
        for o in range(0, 3 * CHUNK, CHUNK):
            f.program(off + o, bytes(pattern[o:o + CHUNK]))
        dt = time.time() - t
        log(f'programmed 96 KiB in {dt:.2f} s ({96 / dt:.0f} KiB/s)')
        u = 3 * CHUNK + 0x100
        program_raw(f, off + u, bytes(pattern[u:u + 0x400]))
        log('unaligned multi-packet program (1 KiB at +0x18100) returned')
        f.read_mode()
        expect = bytes(pattern[:3 * CHUNK]) + b'\xff' * 0x100 + bytes(pattern[u:u + 0x400])
        expect += b'\xff' * (size - len(expect))
        got = c.read(off, size)
        d = first_diff(got, expect)
        log('read back matches:', d is None, '' if d is None else f'first difference at {off + d:#x}')
        log('status:', w.status())

        # put the original contents back
        log('blocks restored to their original contents:', restore(f, c, off, before))

        # SRAM: last 4 KiB, after every save
        old = c.read_sram()
        if old != ref_sram:
            log('SRAM differs from the backup: SRAM test skipped')
        else:
            pat = os.urandom(0x1000)
            c.write_sram(SRAM_TEST, pat)        # verifies by reading back
            now = c.read_sram()
            log('SRAM write (0x04) ok, only the test area changed:',
                now[SRAM_TEST:SRAM_TEST + 0x1000] == pat
                and now[:SRAM_TEST] == old[:SRAM_TEST] and now[SRAM_TEST + 0x1000:] == old[SRAM_TEST + 0x1000:])
            c.write_sram(SRAM_TEST, old[SRAM_TEST:SRAM_TEST + 0x1000])
            log('SRAM restored:', c.read_sram() == ref_sram)

        log('comparing the whole cart with the backup...')
        t = time.time()
        img = c.read(0, 32 * MIB)
        log(f'32 MiB read in {time.time() - t:.1f} s; identical to the backup: {img == ref}')
        if img != ref:
            log('first difference at', hex(first_diff(img, ref)))
        log('status:', w.status())


if __name__ == '__main__':
    main()
