"""Dump a GBA cart ROM through the EZ-Writer (read-only: commands 0x05, 0x01, 0x06).

Size detection: past the end of a ROM chip nothing drives the bus and the cart returns the latched
halfword address instead of data; sizes are probed at powers of two from 1 MiB.
The whole image is read twice and compared.

Usage: dump_rom.py out.gba [max_mib]   (default max 32)
"""
import hashlib
import sys
import time
import zlib
import usb.core
import usb.backend.libusb1
import libusb_package

MIB = 1 << 20
be = usb.backend.libusb1.get_backend(find_library=libusb_package.find_library)
dev = usb.core.find(idVendor=0x0548, idProduct=0x1005, backend=be)
if dev is None:
    sys.exit('0548:1005 not found: run tools/load_fw.py first')
dev.set_configuration()


def read(byte_addr, n):
    a = byte_addr // 2
    dev.write(0x04, bytes([0x01, a & 0xFF, (a >> 8) & 0xFF, (a >> 16) & 0xFF]), timeout=1000)
    time.sleep(0.005)
    return bytes(dev.read(0x82, n, timeout=60000))


PROBE = 0x2AA8  # byte offset with a distinctive low address (halfword 0x1554)


def no_rom_at(byte_addr):
    """Past the end of a ROM chip nothing drives the bus: the cart returns the latched halfword
    address (repeated, or counting up) instead of data."""
    blk = read(byte_addr + PROBE, 64)
    words = [int.from_bytes(blk[i:i + 2], 'little') for i in range(0, 64, 2)]
    base = ((byte_addr + PROBE) // 2) & 0xFFFF
    return all(w == base for w in words) or all(w == (base + i) & 0xFFFF for i, w in enumerate(words))


def rom_size(max_bytes):
    size = MIB
    while size < max_bytes and not no_rom_at(size):
        size *= 2
    return size


def dump(size, progress=True):
    out = bytearray()
    for addr in range(0, size, MIB):
        out += read(addr, MIB)
        if progress:
            print(f'\r  {len(out) // MIB}/{size // MIB} MiB', end='', flush=True)
    if progress:
        print()
    return bytes(out)


def main():
    path = sys.argv[1]
    max_bytes = (int(sys.argv[2]) if len(sys.argv) > 2 else 32) * MIB
    dev.write(0x04, b'\x05', timeout=1000)
    try:
        time.sleep(0.005)
        t = time.time()
        size = rom_size(max_bytes)
        print(f'ROM size: {size // MIB} MiB')
        print('pass 1')
        a = dump(size)
        print('pass 2')
        b = read_n(len(a))
        dt = time.time() - t
    finally:
        dev.write(0x04, b'\x06', timeout=1000)
    if a != b:
        diff = next(i for i in range(len(a)) if a[i] != b[i])
        sys.exit(f'passes differ (first at 0x{diff:X}); nothing written')
    open(path, 'wb').write(a)
    h = a[0xA0:0xC0]
    print(f'{path}: {len(a)} bytes ({len(a) / MIB:g} MiB) in {dt:.1f} s, both passes identical')
    print(f'title {h[:12].decode("ascii", "replace").rstrip(chr(0))!r} code {h[12:16].decode("ascii", "replace")}')
    print(f'CRC32 {zlib.crc32(a):08X}  MD5 {hashlib.md5(a).hexdigest()}  SHA1 {hashlib.sha1(a).hexdigest()}')


def read_n(n):
    out = bytearray()
    for addr in range(0, n, MIB):
        out += read(addr, min(MIB, n - addr))
    return bytes(out)


if __name__ == '__main__':
    main()
