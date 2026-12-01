"""List Thumb BL call sites to given functions in a GBA ROM. Usage: gba_calls.py rom.gba func[,func...]"""
import sys, struct
rom = open(sys.argv[1], 'rb').read()
targets = {int(x, 16) for x in sys.argv[2].split(',')}
for i in range(0, len(rom) - 4, 2):
    h1, h2 = struct.unpack_from('<HH', rom, i)
    if h1 >> 11 == 0b11110 and h2 >> 11 == 0b11111:
        off = ((h1 & 0x7FF) << 12) | ((h2 & 0x7FF) << 1)
        if off & 0x400000:
            off -= 0x800000
        tgt = i + 4 + off
        if tgt in targets:
            print(f'{i:#07x} -> {tgt:#07x}')
