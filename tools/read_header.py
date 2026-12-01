"""Read-only test: read the first bytes of the cart ROM with command 0x01 and decode the GBA header.

Only sends the 0x01 read command (address phase + /RD pulses); never writes to the cart.
Usage: read_header.py [nbytes] [out.bin]
"""
import sys
import time
import usb.core
import usb.backend.libusb1
import libusb_package

be = usb.backend.libusb1.get_backend(find_library=libusb_package.find_library)
dev = usb.core.find(idVendor=0x0548, idProduct=0x1005, backend=be)
if dev is None:
    sys.exit('0548:1005 not found: run tools/load_fw.py first')
dev.set_configuration()

n = int(sys.argv[1], 0) if len(sys.argv) > 1 else 256
n = (n + 63) // 64 * 64
addr = 0  # halfword address
# 0x05 opens a session: without it the firmware's main loop idles the bus between packets
# and every packet after the first comes from a random address.
dev.write(0x04, b'\x05', timeout=1000)
try:
    time.sleep(0.005)
    dev.write(0x04, bytes([0x01, addr & 0xFF, (addr >> 8) & 0xFF, (addr >> 16) & 0xFF]), timeout=1000)
    time.sleep(0.005)
    data = bytes(dev.read(0x82, n, timeout=60000))
finally:
    dev.write(0x04, b'\x06', timeout=1000)  # close the session

for k in range(0, min(len(data), 256), 16):
    c = data[k:k + 16]
    print(f'{k:04X}: {c.hex(" ")}  {"".join(chr(x) if 32 <= x < 127 else "." for x in c)}')

if len(data) >= 0xC0:
    title = data[0xA0:0xAC].decode('ascii', 'replace').rstrip('\0')
    code = data[0xAC:0xB0].decode('ascii', 'replace')
    maker = data[0xB0:0xB2].decode('ascii', 'replace')
    chk = (-sum(data[0xA0:0xBD]) - 0x19) & 0xFF
    print(f'\ntitle={title!r} code={code!r} maker={maker!r} fixed96h={data[0xB2]:02X} '
          f'version={data[0xBC]} complement={data[0xBD]:02X} (computed {chk:02X}, '
          f'{"OK" if chk == data[0xBD] else "MISMATCH"})')

if len(sys.argv) > 2:
    open(sys.argv[2], 'wb').write(data)
