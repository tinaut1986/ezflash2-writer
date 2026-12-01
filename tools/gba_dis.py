"""Disassemble a GBA ROM range as Thumb (default) or ARM, resolving PC-relative literal loads.
Usage: gba_dis.py rom.gba start end [arm]"""
import sys, struct, capstone
rom = open(sys.argv[1], 'rb').read()
a, b = int(sys.argv[2], 16), int(sys.argv[3], 16)
arm = len(sys.argv) > 4
md = capstone.Cs(capstone.CS_ARCH_ARM, capstone.CS_MODE_ARM if arm else capstone.CS_MODE_THUMB)
md.skipdata = True
for ins in md.disasm(rom[a:b], 0x08000000 + a):
    extra = ''
    if ins.mnemonic.startswith('ldr') and '[pc' in ins.op_str:
        try:
            imm = int(ins.op_str.split('#')[-1].rstrip(']'), 0)
            pc = (ins.address + (8 if arm else 4)) & ~3
            lit = pc + imm - 0x08000000
            extra = f'   ; =0x{struct.unpack_from("<I", rom, lit)[0]:08X}'
        except Exception:
            pass
    print(f'{ins.address - 0x08000000:06X}: {ins.mnemonic:8s} {ins.op_str}{extra}')
