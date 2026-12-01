"""Find code that loads given literal-pool addresses in a GBA ROM (Thumb and ARM), print the function.
Usage: gba_xref.py rom.gba lit_addr[,lit_addr...] [context_before]"""
import sys, struct, capstone
rom = open(sys.argv[1], 'rb').read()
lits = [int(x, 16) for x in sys.argv[2].split(',')]
before = int(sys.argv[3], 16) if len(sys.argv) > 3 else 0x60
BASE = 0x08000000
th = capstone.Cs(capstone.CS_ARCH_ARM, capstone.CS_MODE_THUMB)
hits = set()
for i in range(0, len(rom) - 2, 2):  # Thumb LDR Rd,[PC,#imm8*4]: 01001ddd iiiiiiii
    h = struct.unpack_from('<H', rom, i)[0]
    if h >> 11 == 0b01001:
        tgt = ((i + 4) & ~3) + (h & 0xFF) * 4
        if tgt in lits:
            hits.add(('T', i))
for i in range(0, len(rom) - 4, 4):  # ARM LDR Rd,[PC,#imm12]
    w = struct.unpack_from('<I', rom, i)[0]
    if w & 0x0F7F0000 == 0x051F0000:
        off = w & 0xFFF
        tgt = i + 8 + (off if w & (1 << 23) else -off)
        if tgt in lits:
            hits.add(('A', i))
for mode, i in sorted(hits, key=lambda x: x[1]):
    print(f'== {mode} load at {i:#x}')
