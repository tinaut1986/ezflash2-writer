"""List call sites of chosen imports in a 32-bit PE, with a short disassembly before each call.
Usage: pe_xrefs.py file.exe ImportName [ImportName...]"""
import sys, pefile, capstone
pe = pefile.PE(sys.argv[1])
want = set(sys.argv[2:])
iat = {}
for e in pe.DIRECTORY_ENTRY_IMPORT:
    for imp in e.imports:
        if imp.name and imp.name.decode() in want:
            iat[imp.address] = imp.name.decode()
base = pe.OPTIONAL_HEADER.ImageBase
md = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_32)
md.skipdata = True
for s in pe.sections:
    if not s.Characteristics & 0x20000000:
        continue
    code = s.get_data(); va = base + s.VirtualAddress
    insns = list(md.disasm(code, va))
    for i, ins in enumerate(insns):
        for a, name in iat.items():
            if ins.mnemonic in ('call', 'jmp', 'mov') and f'0x{a:x}' in ins.op_str:
                print(f'--- {name} at {ins.address:08X}')
                for p in insns[max(0, i - 14):i + 1]:
                    print(f'  {p.address:08X}: {p.mnemonic} {p.op_str}')
