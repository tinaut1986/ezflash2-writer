"""EZClient (emulated x86) -> writer firmware (emulated 8051) -> simulated cart, for one flash family.

    py chain.py EZClient.exe fw.hex family [image]
Identifies the flash, then has the matching EZClient class erase block 0 and program 4 KiB, and checks the
cart contents."""
import os, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ezsim
from ezemu import EZEmu
from ezfw import FirmwareWriter

CLASSES = {0x1212: 0x45C814, 0x1010C0C: 0x45C814, 0x18188989: 0x45C884, 0x17178989: 0x45C884,
           0x01880188: 0x45C71C, 0x22B92200: 0x45CAB4, 0x88018801: 0x45C8F4, 0x2A1C2A1C: 0x45C6AC,
           0x201C1C20: 0x45C6AC}


def setup(exe, hexfile, fam, image, log, ctor=None):
    cart = ezsim.Cart(ezsim.FAMILIES[fam] if isinstance(fam, str) else fam, image)
    fw = FirmwareWriter(cart, log, hexfile)
    emu = EZEmu(exe, fw, log)
    dev = emu.alloc(0x3460)
    if ctor:
        emu.call(ctor, this=dev)                             # the class's own constructor
    else:
        emu.w32(dev, 0x45C78C)
    if not emu.u32(dev + 0x3438):
        emu.w32(dev + 0x3438, emu.alloc(0x20))
    hp = emu.alloc(4)
    emu.call(0x422830, this=dev, args=[hp])
    return cart, fw, emu, dev, hp


def reg(emu, dev, hp, r, v):
    seq = [(0xFF0000, 0xD2FF), (0, 0x15FF), (0x10000, 0xD2FF), (0x20000, 0x15FF), (r, v), (0xFE0000, 0x15FF)]
    for a, d in seq:
        emu.call(0x422460, this=dev, args=[hp, a, d])


def main():
    exe, hexfile, fam = sys.argv[1:4]
    image = open(sys.argv[4], 'rb').read() if len(sys.argv) > 4 else bytes(range(256)) * 0x2000
    lines = []
    cart, fw, emu, dev, hp = setup(exe, hexfile, fam, image, lines.append)
    t = time.time()
    emu.call(0x4225B0, this=dev, args=[hp])                  # session open
    reg(emu, dev, hp, 0xE20000, 0x15FF)                      # flash commands on
    ident = emu.call(0x423830, this=dev, args=[hp])
    print(f'{fam}: id {ident:08X} ({time.time() - t:.1f} s) {emu.failed or ""}')
    vt = CLASSES.get(ident)
    if vt is None:
        print('  no class for this id')
        return
    emu.w32(dev, vt)
    data = bytes((i * 7 + 3) & 0xFF for i in range(0x1000))
    buf = emu.alloc(len(data))
    emu.uc.mem_write(buf, data)
    m = lambda slot: emu.u32(vt + slot)
    emu.call(m(0x1C), this=dev, args=[hp])                   # flash reset (read mode)
    fw.bus.trace = True
    n0 = len(lines)
    r = emu.call(m(0x2C), this=dev, args=[hp, 0])            # erase block at 0
    print(f'  erase -> {r:08X} {emu.failed or ""}; bus ops {len(lines) - n0}')
    fw.bus.trace = False
    r = emu.call(m(0x20), this=dev, args=[hp, 0, buf, len(data)])   # program
    print(f'  program -> {r:08X} {emu.failed or ""}')
    emu.call(m(0x1C), this=dev, args=[hp])
    for c in cart.chips:
        c.mode = 'read'                                      # read back the array whatever happened
    got = bytearray()
    for w in range(len(data) // 2):
        v = cart.read(w)
        got += bytes([v & 0xFF, v >> 8])
    bad = sum(1 for a, b in zip(got, data) if a != b)
    print(f'  cart after: {bad} bytes differ of {len(data)}; first {got[:8].hex()} want {data[:8].hex()}')
    open(f'chain_{fam}.log', 'w').write('\n'.join(lines))


if __name__ == '__main__':
    main()
