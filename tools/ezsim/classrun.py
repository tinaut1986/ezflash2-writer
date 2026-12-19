"""Run one EZClient device class (by vtable) through the original firmware against a family; print the bus."""
import sys
sys.path.insert(0, '.')
import ezsim
from chain import setup, reg

EXE = 'C:/Users/Tinaut1986/AppData/Local/Temp/claude/s/413821614874/scratchpad/EZClient.exe'
FW = '../../fw/ezwinit_0.hex'


def run(fam, vt, nbytes=0x100, show=True, ctor=None):
    lines = []
    cart, fw, emu, dev, hp = setup(EXE, FW, fam, bytes(range(256)) * 0x2000, lines.append, ctor)
    emu.call(0x4225B0, this=dev, args=[hp])
    reg(emu, dev, hp, 0xE20000, 0x15FF)
    if not ctor:
        emu.w32(dev, vt)
    m = lambda slot: emu.u32(vt + slot)
    data = bytes((i * 7 + 3) & 0xFF for i in range(nbytes))
    buf = emu.alloc(len(data))
    emu.uc.mem_write(buf, data)
    fw.bus.trace = True
    out = {}
    for name, slot, args in (('reset', 0x1C, [hp]), ('erase', 0x2C, [hp, 0]), ('program', 0x20, [hp, 0, buf, len(data)])):
        n0 = len(lines)
        r = emu.call(m(slot), this=dev, args=args)
        out[name] = lines[n0:]
        if show:
            print(f'== {name} -> {r:08X} {emu.failed or ""} ({len(lines) - n0} lines)')
            for l in lines[n0:n0 + int(__import__("os").environ.get("SHOW", "60"))]:
                print(l)
    for c in cart.chips:
        c.mode = 'read'
    got = bytearray()
    for w in range(len(data) // 2):
        v = cart.read(w)
        got += bytes([v & 0xFF, v >> 8])
    bad = sum(1 for a, b in zip(got, data) if a != b)
    print(f'== result: {bad} of {len(data)} bytes differ')
    return out, bad


if __name__ == '__main__':
    fam = dict(ezsim.FAMILIES['intel128'])
    fam['cmd'] = sys.argv[2] if len(sys.argv) > 2 else 'intel'
    fam['chips'] = int(sys.argv[3]) if len(sys.argv) > 3 else 2
    run(fam, int(sys.argv[1], 16))
