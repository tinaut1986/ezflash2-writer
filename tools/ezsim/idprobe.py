"""Find what flash answers make EZClient pick each ID: try ID maps (hw address -> value in ID mode)."""
import sys
sys.path.insert(0, '.')
import ezsim
from ezemu import EZEmu
EXE = 'C:/Users/Tinaut1986/AppData/Local/Temp/claude/s/413821614874/scratchpad/EZClient.exe'


def ident(fam, lines=None):
    lines = [] if lines is None else lines
    cart = ezsim.Cart(fam, bytes(range(256)) * 0x1000)
    cart.flashcmd = True
    emu = EZEmu(EXE, ezsim.Writer(cart, lines.append), lines.append)
    dev = emu.alloc(0x3460); emu.w32(dev, 0x45C78C); emu.w32(dev + 0x3438, emu.alloc(0x20))
    hp = emu.alloc(4); emu.call(0x422830, this=dev, args=[hp])
    return emu.call(0x423830, this=dev, args=[hp])


def intel(idmap, cmd='intel'):
    return {'cmd': cmd, 'unlock': (0x555, 0x2AA), 'block_words': 0x10000, 'id': {}, 'idmap': idmap}


if __name__ == '__main__':
    tests = {
        'sharp 8801': {4: 0x8801, 5: 0x8801, 6: 0x8801, 7: 0x8801},
        'st 20': {4: 0x20, 5: 0x20, 6: 0x20, 7: 0x20},
        'st 2A': {4: 0x2A, 5: 0x2A, 6: 0x2A, 7: 0x2A},
    }
    for x in (0x2A, 0x2B, 0x20, 0x21, 0x39, 0xB8, 0xB9):
        for y in (0x2A, 0x2B, 0x20, 0x21, 0x39, 0xB8, 0xB9):
            tests[f'eon {x:02X}/{y:02X}'] = {0: 0x1C, 0x1000: 0x1C, 0x802000: 0x1C, 0x803000: 0x1C,
                                             1: y, 0x1001: x, 0x802001: y, 0x803001: x}
    seen = {}
    for name, m in tests.items():
        r = ident(intel(m))
        seen.setdefault(r, []).append(name)
    for r, names in seen.items():
        print(f'{r:08X}: {", ".join(names)}')
