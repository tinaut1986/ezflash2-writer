"""Disassemble a VA range of a 32-bit PE, or list callers of an address.
Usage: pe_dis.py file start end | pe_dis.py file --callers addr [addr...]"""
import sys, pefile, capstone
pe = pefile.PE(sys.argv[1]); base = pe.OPTIONAL_HEADER.ImageBase
md = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_32); md.skipdata = True
text = next(s for s in pe.sections if s.Name.startswith(b'.text'))
tva = base + text.VirtualAddress; tdata = text.get_data()
if sys.argv[2] == '--callers':
    targets = {int(a, 16) for a in sys.argv[3:]}
    for ins in md.disasm(tdata, tva):
        if ins.mnemonic in ('call', 'jmp') and ins.op_str.startswith('0x') and int(ins.op_str, 16) in targets:
            print(f'{ins.address:08X}: {ins.mnemonic} {ins.op_str}')
else:
    a, b = int(sys.argv[2], 16), int(sys.argv[3], 16)
    for ins in md.disasm(tdata[a - tva:b - tva], a):
        print(f'{ins.address:08X}: {ins.mnemonic} {ins.op_str}')
