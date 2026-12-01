"""Upload the EZ-Writer firmware to a cold AN2131 (0547:2131) through WinUSB/libusb.

Uses the chip's built-in vendor request 0xA0 (RAM write). The 8051 is held in reset by
writing 1 to CPUCS (0x7F92), the firmware is written, then CPUCS = 0 starts it and the
device re-enumerates as 0548:1005.
"""
import sys, time
import usb.core, usb.backend.libusb1, libusb_package

CPUCS = 0x7F92
backend = usb.backend.libusb1.get_backend(find_library=libusb_package.find_library)

def records(path):
    for line in open(path):
        b = bytes.fromhex(line.strip()[1:])
        if b[3] == 0:
            yield (b[1] << 8) | b[2], b[4:4 + b[0]]

def main(hexfile):
    dev = usb.core.find(idVendor=0x0547, idProduct=0x2131, backend=backend)
    if dev is None:
        sys.exit('0547:2131 not found (already loaded, or no WinUSB driver)')
    poke = lambda addr, data: dev.ctrl_transfer(0x40, 0xA0, addr, 0, data, timeout=1000)
    poke(CPUCS, b'\x01')
    n = 0
    for addr, data in records(hexfile):
        poke(addr, data); n += len(data)
    # read back to verify
    bad = 0
    for addr, data in records(hexfile):
        if bytes(dev.ctrl_transfer(0xC0, 0xA0, addr, 0, len(data), timeout=1000)) != data:
            bad += 1
    print(f'wrote {n} bytes, {bad} records differ on read-back')
    if bad:
        sys.exit('verify failed, 8051 left in reset')
    try:
        poke(CPUCS, b'\x00')
    except usb.core.USBError:
        pass  # device may drop off the bus right away
    usb.util.dispose_resources(dev)
    for _ in range(30):
        time.sleep(0.2)
        warm = usb.core.find(idVendor=0x0548, idProduct=0x1005, backend=backend)
        if warm is not None:
            print('re-enumerated as 0548:1005'); return
    print('0548:1005 not seen through libusb yet (it probably has no driver yet)')

if __name__ == '__main__':
    main(sys.argv[1] if len(sys.argv) > 1 else 'fw/ezwinit_0.hex')
