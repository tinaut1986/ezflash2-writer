"""Small 8051 disassembler with AN2131 (EZ-USB) register names.

Usage: dis8051.py file.hex [start end]   (addresses in hex)
"""
import sys

XREG = {  # EZ-USB AN2131 external registers
    0x7F92: 'CPUCS', 0x7F93: 'PORTACFG', 0x7F94: 'PORTBCFG', 0x7F95: 'PORTCCFG',
    0x7F96: 'OUTA', 0x7F97: 'OUTB', 0x7F98: 'OUTC', 0x7F99: 'PINSA', 0x7F9A: 'PINSB', 0x7F9B: 'PINSC',
    0x7F9C: 'OEA', 0x7F9D: 'OEB', 0x7F9E: 'OEC', 0x7FA5: 'I2CS', 0x7FA6: 'I2DAT', 0x7FA8: 'IVEC',
    0x7FA9: 'IN07IRQ', 0x7FAA: 'OUT07IRQ', 0x7FAB: 'USBIRQ', 0x7FAC: 'IN07IEN', 0x7FAD: 'OUT07IEN',
    0x7FAE: 'USBIEN', 0x7FAF: 'USBBAV', 0x7FB4: 'EP0CS', 0x7FB5: 'IN0BC',
    0x7FC5: 'OUT0BC', 0x7FD4: 'SUDPTRH', 0x7FD5: 'SUDPTRL', 0x7FD6: 'USBCS', 0x7FD7: 'TOGCTL',
    0x7FD8: 'USBFRAMEL', 0x7FDD: 'USBPAIR', 0x7FDE: 'IN07VAL', 0x7FDF: 'OUT07VAL', 0x7FE2: 'FASTXFR',
    0x7FE3: 'AUTOPTRH', 0x7FE4: 'AUTOPTRL', 0x7FE5: 'AUTODATA', 0x7FE8: 'SETUPDAT',
    0x7F00: 'IN0BUF', 0x7EC0: 'OUT0BUF',
}
for n in range(1, 8):
    XREG[0x7FB4 + 2 * n] = f'IN{n}CS'
    XREG[0x7FB5 + 2 * n] = f'IN{n}BC'
    XREG[0x7FC4 + 2 * n] = f'OUT{n}CS'
    XREG[0x7FC5 + 2 * n] = f'OUT{n}BC'
    # EZ-USB TRM buffer map: IN1BUF 7E80, OUT1BUF 7E40, IN2BUF 7E00, OUT2BUF 7DC0 ... OUT7BUF 7B40
    XREG[0x7E80 - 0x80 * (n - 1)] = f'IN{n}BUF'
    XREG[0x7E40 - 0x80 * (n - 1)] = f'OUT{n}BUF'

SFR = {0x80: 'P0', 0x81: 'SP', 0x82: 'DPL', 0x83: 'DPH', 0x84: 'DPL1', 0x85: 'DPH1', 0x86: 'DPS',
       0x87: 'PCON', 0x88: 'TCON', 0x89: 'TMOD', 0x8A: 'TL0', 0x8B: 'TL1', 0x8C: 'TH0', 0x8D: 'TH1',
       0x8E: 'CKCON', 0x90: 'P1', 0x91: 'EXIF', 0x92: 'MPAGE', 0x98: 'SCON0', 0x99: 'SBUF0', 0xA0: 'P2',
       0xA8: 'IE', 0xB0: 'P3', 0xB8: 'IP', 0xC0: 'SCON1', 0xC1: 'SBUF1', 0xC8: 'T2CON', 0xD0: 'PSW',
       0xD8: 'EICON', 0xE0: 'ACC', 0xE8: 'EIE', 0xF0: 'B', 0xF8: 'EIP'}


def d(a):
    return SFR.get(a, f'{a:02X}h') if a >= 0x80 else f'{a:02X}h'


def bit(b):
    if b < 0x80:
        return f'{0x20 + b // 8:02X}h.{b % 8}'
    base = b & 0xF8
    return f'{SFR.get(base, f"{base:02X}h")}.{b & 7}'


def rel(pc, o):
    return (pc + (o - 256 if o > 127 else o)) & 0xFFFF


ALU = {0: 'INC {}', 1: 'DEC {}', 2: 'ADD A,{}', 3: 'ADDC A,{}', 4: 'ORL A,{}', 5: 'ANL A,{}',
       6: 'XRL A,{}', 9: 'SUBB A,{}', 0xC: 'XCH A,{}', 0xD: 'XCHD A,{}', 0xE: 'MOV A,{}', 0xF: 'MOV {},A'}


def dis(m, pc):
    """Return (length, text, flow) where flow is a list of branch targets and 'stop' if no fall-through."""
    op, b1, b2 = m[pc], m[pc + 1], m[pc + 2]
    a16 = (b1 << 8) | b2
    lo, hi = op & 0x0F, op >> 4
    if op & 0x1F == 0x01:
        t = ((pc + 2) & 0xF800) | ((op >> 5) << 8) | b1
        return 2, f'AJMP {t:04X}h', [t, 'stop']
    if op & 0x1F == 0x11:
        t = ((pc + 2) & 0xF800) | ((op >> 5) << 8) | b1
        return 2, f'ACALL {t:04X}h', [t]
    if lo >= 6 and op not in (0xA6, 0xA7) or op in (0xA6, 0xA7):
        if lo in (6, 7):
            R = f'@R{op & 1}'
        elif lo >= 8:
            R = f'R{op & 7}'
        else:
            R = None
        if R:
            if hi == 7:
                return 2, f'MOV {R},#{b1:02X}h', []
            if hi == 8:
                return 2, f'MOV {d(b1)},{R}', []
            if hi == 0xA:
                return 2, f'MOV {R},{d(b1)}', []
            if hi == 0xB:
                t = rel(pc + 3, b2)
                return 3, f'CJNE {R},#{b1:02X}h,{t:04X}h', [t]
            if hi == 0xD and lo >= 8:
                t = rel(pc + 2, b1)
                return 2, f'DJNZ {R},{t:04X}h', [t]
            if hi == 0xD and lo in (6, 7):
                return 1, f'XCHD A,{R}', []
            return 1, ALU[hi].format(R), []
    T = {
        0x00: (1, 'NOP'), 0x03: (1, 'RR A'), 0x04: (1, 'INC A'), 0x05: (2, f'INC {d(b1)}'),
        0x13: (1, 'RRC A'), 0x14: (1, 'DEC A'), 0x15: (2, f'DEC {d(b1)}'), 0x23: (1, 'RL A'),
        0x24: (2, f'ADD A,#{b1:02X}h'), 0x25: (2, f'ADD A,{d(b1)}'), 0x33: (1, 'RLC A'),
        0x34: (2, f'ADDC A,#{b1:02X}h'), 0x35: (2, f'ADDC A,{d(b1)}'), 0x42: (2, f'ORL {d(b1)},A'),
        0x43: (3, f'ORL {d(b1)},#{b2:02X}h'), 0x44: (2, f'ORL A,#{b1:02X}h'), 0x45: (2, f'ORL A,{d(b1)}'),
        0x52: (2, f'ANL {d(b1)},A'), 0x53: (3, f'ANL {d(b1)},#{b2:02X}h'), 0x54: (2, f'ANL A,#{b1:02X}h'),
        0x55: (2, f'ANL A,{d(b1)}'), 0x62: (2, f'XRL {d(b1)},A'), 0x63: (3, f'XRL {d(b1)},#{b2:02X}h'),
        0x64: (2, f'XRL A,#{b1:02X}h'), 0x65: (2, f'XRL A,{d(b1)}'), 0x72: (2, f'ORL C,{bit(b1)}'),
        0x74: (2, f'MOV A,#{b1:02X}h'), 0x75: (3, f'MOV {d(b1)},#{b2:02X}h'), 0x82: (2, f'ANL C,{bit(b1)}'),
        0x83: (1, 'MOVC A,@A+PC'), 0x84: (1, 'DIV AB'), 0x85: (3, f'MOV {d(b2)},{d(b1)}'),
        0x90: (3, f'MOV DPTR,#{a16:04X}h' + (f'   ; {XREG[a16]}' if a16 in XREG else '')),
        0x92: (2, f'MOV {bit(b1)},C'), 0x93: (1, 'MOVC A,@A+DPTR'), 0x94: (2, f'SUBB A,#{b1:02X}h'),
        0x95: (2, f'SUBB A,{d(b1)}'), 0xA0: (2, f'ORL C,/{bit(b1)}'), 0xA2: (2, f'MOV C,{bit(b1)}'),
        0xA3: (1, 'INC DPTR'), 0xA4: (1, 'MUL AB'), 0xA5: (1, 'DB A5h'), 0xB0: (2, f'ANL C,/{bit(b1)}'),
        0xB2: (2, f'CPL {bit(b1)}'), 0xB3: (1, 'CPL C'), 0xC0: (2, f'PUSH {d(b1)}'), 0xC2: (2, f'CLR {bit(b1)}'),
        0xC3: (1, 'CLR C'), 0xC4: (1, 'SWAP A'), 0xC5: (2, f'XCH A,{d(b1)}'), 0xD0: (2, f'POP {d(b1)}'),
        0xD2: (2, f'SETB {bit(b1)}'), 0xD3: (1, 'SETB C'), 0xD4: (1, 'DA A'), 0xE0: (1, 'MOVX A,@DPTR'),
        0xE2: (1, 'MOVX A,@R0'), 0xE3: (1, 'MOVX A,@R1'), 0xE4: (1, 'CLR A'), 0xE5: (2, f'MOV A,{d(b1)}'),
        0xF0: (1, 'MOVX @DPTR,A'), 0xF2: (1, 'MOVX @R0,A'), 0xF3: (1, 'MOVX @R1,A'), 0xF4: (1, 'CPL A'),
        0xF5: (2, f'MOV {d(b1)},A'),
    }
    if op in T:
        n, s = T[op]
        return n, s, []
    if op == 0x02:
        return 3, f'LJMP {a16:04X}h', [a16, 'stop']
    if op == 0x12:
        return 3, f'LCALL {a16:04X}h', [a16]
    if op in (0x22, 0x32):
        return 1, 'RET' if op == 0x22 else 'RETI', ['stop']
    if op == 0x73:
        return 1, 'JMP @A+DPTR', ['stop']
    if op == 0x80:
        t = rel(pc + 2, b1)
        return 2, f'SJMP {t:04X}h', [t, 'stop']
    if op in (0x40, 0x50, 0x60, 0x70):
        t = rel(pc + 2, b1)
        return 2, f'{ {0x40: "JC", 0x50: "JNC", 0x60: "JZ", 0x70: "JNZ"}[op]} {t:04X}h', [t]
    if op in (0x10, 0x20, 0x30):
        t = rel(pc + 3, b2)
        return 3, f'{ {0x10: "JBC", 0x20: "JB", 0x30: "JNB"}[op]} {bit(b1)},{t:04X}h', [t]
    if op == 0xB4:
        t = rel(pc + 3, b2)
        return 3, f'CJNE A,#{b1:02X}h,{t:04X}h', [t]
    if op == 0xB5:
        t = rel(pc + 3, b2)
        return 3, f'CJNE A,{d(b1)},{t:04X}h', [t]
    if op == 0xD5:
        t = rel(pc + 3, b2)
        return 3, f'DJNZ {d(b1)},{t:04X}h', [t]
    if op == 0xF6 or op == 0xF7:
        return 1, f'MOV @R{op & 1},A', []
    return 1, f'DB {op:02X}h', []


def load(path):
    m = bytearray(0x10003)
    used = bytearray(0x10000)
    for line in open(path):
        b = bytes.fromhex(line.strip()[1:])
        if b[3] == 0:
            a = (b[1] << 8) | b[2]
            m[a:a + b[0]] = b[4:4 + b[0]]
            for k in range(a, a + b[0]):
                used[k] = 1
    return m, used


def trace(m, entries):
    """Recursive-descent: return the set of addresses that start an instruction."""
    code, todo = {}, list(entries)
    while todo:
        pc = todo.pop()
        while pc not in code and pc < 0x2000:
            n, txt, flow = dis(m, pc)
            code[pc] = n
            for t in flow:
                if t != 'stop':
                    todo.append(t)
            if 'stop' in flow:
                break
            pc += n
    return code


if __name__ == '__main__':
    m, used = load(sys.argv[1])
    entries = [int(x, 16) for x in sys.argv[2:]] or [0x0000, 0x0003, 0x000B, 0x0013, 0x001B, 0x0023,
                                                     0x002B, 0x0033, 0x003B, 0x0043, 0x004B, 0x0053, 0x005B, 0x0063]
    code = trace(m, entries)
    end = max(i for i in range(0x10000) if used[i]) + 1
    pc = 0
    while pc < end:
        if pc in code:
            n, txt, _ = dis(m, pc)
            print(f'{pc:04X}: {m[pc:pc + n].hex(" "):9s} {txt}')
            pc += n
        else:
            s = pc
            while pc < end and pc not in code:
                pc += 1
            for k in range(s, pc, 16):
                chunk = m[k:min(k + 16, pc)]
                asc = ''.join(chr(c) if 32 <= c < 127 else '.' for c in chunk)
                print(f'{k:04X}: DB {chunk.hex(" "):48s} ; {asc}')
