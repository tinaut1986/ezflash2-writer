"""8051 core (enough of the AN2131 / EZ-USB flavour to run the EZ-Writer firmware).

Unified 64 KiB code/xdata space (the AN2131 runs code from its RAM), 256 bytes of internal RAM,
SFRs, dual DPTR (DPS), timer 0, and the USB interrupt (INT2, vector 0x43 with autovectoring).
External hooks: `xread(addr)` / `xwrite(addr, v)` return None / False when they do not handle an
address, so plain RAM is used.
"""

PSW, ACC, B, SP, DPL, DPH, DPL1, DPH1, DPS = 0xD0, 0xE0, 0xF0, 0x81, 0x82, 0x83, 0x84, 0x85, 0x86
IE, EXIF, EIE, TCON, TMOD, TL0, TH0 = 0xA8, 0x91, 0xE8, 0x88, 0x89, 0x8A, 0x8C
CY, AC, OV = 0x80, 0x40, 0x04


class CPU:
    def __init__(self, xread=None, xwrite=None):
        self.x = bytearray(0x10000)
        self.iram = bytearray(256)
        self.sfr = bytearray(256)
        self.pc = 0
        self.sfr[SP] = 7
        self.xread = xread or (lambda a: None)
        self.xwrite = xwrite or (lambda a, v: False)
        self.in_irq = []          # priority levels being serviced (we use one level)
        self.irq_vector = None    # callable -> vector address or None, for INT2 (USB)
        self.cycles = 0
        self.on_reti = None

    # ---------- memory ----------
    def rd_direct(self, a):
        if a < 0x80:
            return self.iram[a]
        if a == PSW:
            p = bin(self.sfr[ACC]).count('1') & 1
            return (self.sfr[PSW] & 0xFE) | p
        return self.sfr[a]

    def wr_direct(self, a, v):
        v &= 0xFF
        if a < 0x80:
            self.iram[a] = v
        else:
            self.sfr[a] = v

    def rd_ind(self, a):
        return self.iram[a]

    def wr_ind(self, a, v):
        self.iram[a] = v & 0xFF

    def rd_x(self, a):
        v = self.xread(a)
        return self.x[a] if v is None else v & 0xFF

    def wr_x(self, a, v):
        if not self.xwrite(a, v & 0xFF):
            self.x[a] = v & 0xFF

    def bit_addr(self, b):
        return (0x20 + (b >> 3), b & 7) if b < 0x80 else (b & 0xF8, b & 7)

    def rd_bit(self, b):
        a, n = self.bit_addr(b)
        return (self.rd_direct(a) >> n) & 1

    def wr_bit(self, b, v):
        a, n = self.bit_addr(b)
        x = self.rd_direct(a)
        self.wr_direct(a, (x | (1 << n)) if v else (x & ~(1 << n)))

    # ---------- registers ----------
    @property
    def a(self):
        return self.sfr[ACC]

    @a.setter
    def a(self, v):
        self.sfr[ACC] = v & 0xFF

    def r(self, n):
        return self.iram[(self.sfr[PSW] & 0x18) + n]

    def setr(self, n, v):
        self.iram[(self.sfr[PSW] & 0x18) + n] = v & 0xFF

    def dptr(self):
        if self.sfr[DPS] & 1:
            return self.sfr[DPL1] | (self.sfr[DPH1] << 8)
        return self.sfr[DPL] | (self.sfr[DPH] << 8)

    def setdptr(self, v):
        v &= 0xFFFF
        if self.sfr[DPS] & 1:
            self.sfr[DPL1], self.sfr[DPH1] = v & 0xFF, v >> 8
        else:
            self.sfr[DPL], self.sfr[DPH] = v & 0xFF, v >> 8

    def cy(self):
        return self.sfr[PSW] >> 7

    def setcy(self, c):
        self.sfr[PSW] = (self.sfr[PSW] & 0x7F) | (0x80 if c else 0)

    def push(self, v):
        self.sfr[SP] = (self.sfr[SP] + 1) & 0xFF
        self.iram[self.sfr[SP]] = v & 0xFF

    def pop(self):
        v = self.iram[self.sfr[SP]]
        self.sfr[SP] = (self.sfr[SP] - 1) & 0xFF
        return v

    def fetch(self):
        v = self.x[self.pc]
        self.pc = (self.pc + 1) & 0xFFFF
        return v

    def rel(self, off):
        return (self.pc + (off - 256 if off >= 128 else off)) & 0xFFFF

    # ---------- arithmetic ----------
    def add(self, v, carry=0):
        a = self.a
        r = a + v + carry
        f = self.sfr[PSW] & ~(CY | AC | OV) & 0xFF
        if r > 0xFF:
            f |= CY
        if (a & 0xF) + (v & 0xF) + carry > 0xF:
            f |= AC
        if ((a ^ r) & (v ^ r) & 0x80):
            f |= OV
        self.sfr[PSW] = f
        self.a = r

    def subb(self, v):
        a = self.a
        c = self.cy()
        r = a - v - c
        f = self.sfr[PSW] & ~(CY | AC | OV) & 0xFF
        if r < 0:
            f |= CY
        if (a & 0xF) - (v & 0xF) - c < 0:
            f |= AC
        if ((a ^ v) & (a ^ r) & 0x80):
            f |= OV
        self.sfr[PSW] = f
        self.a = r

    # ---------- operand helpers for the regular opcode rows ----------
    def src(self, lo):
        """Operand for low nibble 4..F of the ALU rows: #imm, direct, @R0, @R1, R0-R7."""
        if lo == 4:
            return self.fetch()
        if lo == 5:
            return self.rd_direct(self.fetch())
        if lo in (6, 7):
            return self.rd_ind(self.r(lo - 6))
        return self.r(lo - 8)

    def operand_rw(self, lo):
        """(read, write) for low nibble 5..F (direct, @Ri, Rn)."""
        if lo == 5:
            d = self.fetch()
            return (lambda: self.rd_direct(d)), (lambda v: self.wr_direct(d, v))
        if lo in (6, 7):
            i = self.r(lo - 6)
            return (lambda: self.rd_ind(i)), (lambda v: self.wr_ind(i, v))
        n = lo - 8
        return (lambda: self.r(n)), (lambda v: self.setr(n, v))

    # ---------- interrupts ----------
    def interrupt(self, vector):
        self.push(self.pc & 0xFF)
        self.push(self.pc >> 8)
        self.pc = vector
        self.in_irq.append(vector)

    def check_irq(self):
        if self.in_irq or not (self.sfr[IE] & 0x80):
            return
        if (self.sfr[EIE] & 1) and (self.sfr[EXIF] & 0x10) and self.irq_vector:
            v = self.irq_vector()
            if v is not None:
                self.interrupt(v)
                return
        if (self.sfr[IE] & 0x02) and (self.sfr[TCON] & 0x20):
            self.sfr[TCON] &= ~0x20 & 0xFF          # TF0 cleared by hardware on entry
            self.interrupt(0x0B)

    def tick_timer(self, n):
        if not (self.sfr[TCON] & 0x10):             # TR0
            return
        t = self.sfr[TL0] | (self.sfr[TH0] << 8)
        t += n
        if t > 0xFFFF:
            self.sfr[TCON] |= 0x20                  # TF0
            t &= 0xFFFF
        self.sfr[TL0], self.sfr[TH0] = t & 0xFF, t >> 8

    # ---------- execution ----------
    def step(self):
        self.check_irq()
        op = self.fetch()
        self.cycles += 1
        self.tick_timer(4)
        hi, lo = op >> 4, op & 0xF

        # AJMP / ACALL
        if lo == 1:
            t = ((self.pc & 0xF800) | ((op & 0xE0) << 3) | self.fetch())
            if hi & 1:
                self.push(self.pc & 0xFF)
                self.push(self.pc >> 8)
            self.pc = t
            return

        if lo >= 4 and hi in (2, 3, 4, 5, 6, 9):     # ADD, ADDC, ORL, ANL, XRL, SUBB with A
            if lo == 4 or lo >= 5:
                v = self.src(lo)
                if hi == 2:
                    self.add(v)
                elif hi == 3:
                    self.add(v, self.cy())
                elif hi == 4:
                    self.a = self.a | v
                elif hi == 5:
                    self.a = self.a & v
                elif hi == 6:
                    self.a = self.a ^ v
                else:
                    self.subb(v)
                return

        if lo >= 5 and hi in (0, 1):                 # INC / DEC operand
            rd, wr = self.operand_rw(lo)
            wr(rd() + (1 if hi == 0 else -1))
            return
        if lo >= 6 and hi == 7:                      # MOV operand,#imm
            rd, wr = self.operand_rw(lo)
            wr(self.fetch())
            return
        if lo >= 6 and hi == 8:                      # MOV direct,operand
            if lo in (6, 7):
                v = self.rd_ind(self.r(lo - 6))
            else:
                v = self.r(lo - 8)
            self.wr_direct(self.fetch(), v)
            return
        if lo >= 6 and hi == 0xA:                    # MOV operand,direct
            d = self.fetch()
            v = self.rd_direct(d)
            if lo in (6, 7):
                self.wr_ind(self.r(lo - 6), v)
            else:
                self.setr(lo - 8, v)
            return
        if lo >= 6 and hi == 0xB:                    # CJNE operand,#imm,rel
            v = self.rd_ind(self.r(lo - 6)) if lo in (6, 7) else self.r(lo - 8)
            imm, off = self.fetch(), self.fetch()
            self.setcy(v < imm)
            if v != imm:
                self.pc = self.rel(off)
            return
        if lo >= 5 and hi == 0xC:                    # XCH A,operand
            rd, wr = self.operand_rw(lo)
            v = rd()
            wr(self.a)
            self.a = v
            return
        if lo >= 8 and hi == 0xD:                    # DJNZ Rn,rel
            off = self.fetch()
            n = lo - 8
            self.setr(n, self.r(n) - 1)
            if self.r(n):
                self.pc = self.rel(off)
            return
        if lo >= 5 and hi == 0xE:                    # MOV A,operand
            if lo == 5:
                self.a = self.rd_direct(self.fetch())
            elif lo in (6, 7):
                self.a = self.rd_ind(self.r(lo - 6))
            else:
                self.a = self.r(lo - 8)
            return
        if lo >= 5 and hi == 0xF:                    # MOV operand,A
            rd, wr = self.operand_rw(lo)
            wr(self.a)
            return

        f = getattr(self, f'op_{op:02X}', None)
        if f is None:
            raise RuntimeError(f'8051: opcode {op:02X} at {(self.pc - 1) & 0xFFFF:04X}')
        f()

    # ---------- the rest, one by one ----------
    def op_00(self):
        pass

    def op_02(self):
        self.pc = (self.fetch() << 8) | self.fetch()

    def op_03(self):
        a = self.a
        self.a = (a >> 1) | ((a & 1) << 7)

    def op_04(self):
        self.a = self.a + 1

    def op_12(self):
        t = (self.fetch() << 8) | self.fetch()
        self.push(self.pc & 0xFF)
        self.push(self.pc >> 8)
        self.pc = t

    def op_13(self):
        a, c = self.a, self.cy()
        self.setcy(a & 1)
        self.a = (a >> 1) | (c << 7)

    def op_14(self):
        self.a = self.a - 1

    def op_22(self):
        self.pc = self.pop() << 8
        self.pc |= self.pop()

    def op_32(self):
        self.op_22()
        if self.in_irq:
            self.in_irq.pop()
        if self.on_reti:
            self.on_reti()

    def op_23(self):
        a = self.a
        self.a = ((a << 1) | (a >> 7))

    def op_33(self):
        a, c = self.a, self.cy()
        self.setcy(a >> 7)
        self.a = (a << 1) | c

    def op_10(self):  # JBC bit,rel
        b, off = self.fetch(), self.fetch()
        if self.rd_bit(b):
            self.wr_bit(b, 0)
            self.pc = self.rel(off)

    def op_20(self):  # JB
        b, off = self.fetch(), self.fetch()
        if self.rd_bit(b):
            self.pc = self.rel(off)

    def op_30(self):  # JNB
        b, off = self.fetch(), self.fetch()
        if not self.rd_bit(b):
            self.pc = self.rel(off)

    def op_40(self):  # JC
        off = self.fetch()
        if self.cy():
            self.pc = self.rel(off)

    def op_50(self):  # JNC
        off = self.fetch()
        if not self.cy():
            self.pc = self.rel(off)

    def op_60(self):  # JZ
        off = self.fetch()
        if self.a == 0:
            self.pc = self.rel(off)

    def op_70(self):  # JNZ
        off = self.fetch()
        if self.a:
            self.pc = self.rel(off)

    def op_80(self):  # SJMP
        off = self.fetch()
        self.pc = self.rel(off)

    def op_42(self):  # ORL direct,A
        d = self.fetch()
        self.wr_direct(d, self.rd_direct(d) | self.a)

    def op_43(self):  # ORL direct,#imm
        d, v = self.fetch(), self.fetch()
        self.wr_direct(d, self.rd_direct(d) | v)

    def op_52(self):
        d = self.fetch()
        self.wr_direct(d, self.rd_direct(d) & self.a)

    def op_53(self):
        d, v = self.fetch(), self.fetch()
        self.wr_direct(d, self.rd_direct(d) & v)

    def op_62(self):
        d = self.fetch()
        self.wr_direct(d, self.rd_direct(d) ^ self.a)

    def op_63(self):
        d, v = self.fetch(), self.fetch()
        self.wr_direct(d, self.rd_direct(d) ^ v)

    def op_72(self):  # ORL C,bit
        self.setcy(self.cy() | self.rd_bit(self.fetch()))

    def op_A0(self):  # ORL C,/bit
        self.setcy(self.cy() | (1 - self.rd_bit(self.fetch())))

    def op_82(self):  # ANL C,bit
        self.setcy(self.cy() & self.rd_bit(self.fetch()))

    def op_B0(self):  # ANL C,/bit
        self.setcy(self.cy() & (1 - self.rd_bit(self.fetch())))

    def op_73(self):  # JMP @A+DPTR
        self.pc = (self.a + self.dptr()) & 0xFFFF

    def op_74(self):
        self.a = self.fetch()

    def op_75(self):  # MOV direct,#imm
        d, v = self.fetch(), self.fetch()
        self.wr_direct(d, v)

    def op_83(self):  # MOVC A,@A+PC
        self.a = self.x[(self.a + self.pc) & 0xFFFF]

    def op_84(self):  # DIV AB
        a, b = self.a, self.sfr[B]
        f = self.sfr[PSW] & ~(CY | OV) & 0xFF
        if b == 0:
            f |= OV
        else:
            self.a, self.sfr[B] = a // b, a % b
        self.sfr[PSW] = f

    def op_85(self):  # MOV direct,direct (src first)
        s, d = self.fetch(), self.fetch()
        self.wr_direct(d, self.rd_direct(s))

    def op_90(self):
        self.setdptr((self.fetch() << 8) | self.fetch())

    def op_92(self):  # MOV bit,C
        self.wr_bit(self.fetch(), self.cy())

    def op_93(self):  # MOVC A,@A+DPTR
        self.a = self.x[(self.a + self.dptr()) & 0xFFFF]

    def op_A2(self):  # MOV C,bit
        self.setcy(self.rd_bit(self.fetch()))

    def op_A3(self):
        self.setdptr(self.dptr() + 1)

    def op_A4(self):  # MUL AB
        r = self.a * self.sfr[B]
        self.a, self.sfr[B] = r & 0xFF, r >> 8
        f = self.sfr[PSW] & ~(CY | OV) & 0xFF
        if r > 0xFF:
            f |= OV
        self.sfr[PSW] = f

    def op_A5(self):
        raise RuntimeError('8051: reserved opcode A5')

    def op_B2(self):  # CPL bit
        b = self.fetch()
        self.wr_bit(b, 1 - self.rd_bit(b))

    def op_B3(self):
        self.setcy(1 - self.cy())

    def op_B4(self):  # CJNE A,#imm,rel
        imm, off = self.fetch(), self.fetch()
        self.setcy(self.a < imm)
        if self.a != imm:
            self.pc = self.rel(off)

    def op_B5(self):  # CJNE A,direct,rel
        d, off = self.fetch(), self.fetch()
        v = self.rd_direct(d)
        self.setcy(self.a < v)
        if self.a != v:
            self.pc = self.rel(off)

    def op_C0(self):
        self.push(self.rd_direct(self.fetch()))

    def op_D0(self):
        d = self.fetch()
        self.wr_direct(d, self.pop())

    def op_C2(self):
        self.wr_bit(self.fetch(), 0)

    def op_C3(self):
        self.setcy(0)

    def op_C4(self):
        a = self.a
        self.a = ((a << 4) | (a >> 4))

    def op_D2(self):
        self.wr_bit(self.fetch(), 1)

    def op_D3(self):
        self.setcy(1)

    def op_D4(self):  # DA A
        a, f = self.a, self.sfr[PSW]
        if (a & 0xF) > 9 or f & AC:
            a += 6
        if (a > 0x9F) or f & CY or a > 0xFF:
            a += 0x60
        if a > 0xFF:
            self.setcy(1)
        self.a = a

    def op_D5(self):  # DJNZ direct,rel
        d, off = self.fetch(), self.fetch()
        v = (self.rd_direct(d) - 1) & 0xFF
        self.wr_direct(d, v)
        if v:
            self.pc = self.rel(off)

    def op_D6(self):  # XCHD A,@R0
        self._xchd(0)

    def op_D7(self):
        self._xchd(1)

    def _xchd(self, n):
        i = self.r(n)
        v = self.rd_ind(i)
        a = self.a
        self.wr_ind(i, (v & 0xF0) | (a & 0xF))
        self.a = (a & 0xF0) | (v & 0xF)

    def op_C5(self):
        d = self.fetch()
        v = self.rd_direct(d)
        self.wr_direct(d, self.a)
        self.a = v

    def op_E0(self):  # MOVX A,@DPTR
        self.a = self.rd_x(self.dptr())

    def op_F0(self):
        self.wr_x(self.dptr(), self.a)

    def _movx_ri_addr(self, n):
        return (self.sfr[0x92] << 8) | self.r(n)          # MPAGE supplies the high byte

    def op_E2(self):
        self.a = self.rd_x(self._movx_ri_addr(0))

    def op_E3(self):
        self.a = self.rd_x(self._movx_ri_addr(1))

    def op_F2(self):
        self.wr_x(self._movx_ri_addr(0), self.a)

    def op_F3(self):
        self.wr_x(self._movx_ri_addr(1), self.a)

    def op_E4(self):
        self.a = 0

    def op_F4(self):
        self.a = ~self.a

    def op_E5(self):
        self.a = self.rd_direct(self.fetch())

    def op_F5(self):
        self.wr_direct(self.fetch(), self.a)

    def op_C6(self):
        self._xch_ind(0)

    def op_C7(self):
        self._xch_ind(1)

    def _xch_ind(self, n):
        i = self.r(n)
        v = self.rd_ind(i)
        self.wr_ind(i, self.a)
        self.a = v

    def op_05(self):  # INC direct (handled in rows, kept for clarity)
        d = self.fetch()
        self.wr_direct(d, self.rd_direct(d) + 1)

    def op_15(self):
        d = self.fetch()
        self.wr_direct(d, self.rd_direct(d) - 1)

    def op_A3_(self):
        pass

    def op_E6(self):
        self.a = self.rd_ind(self.r(0))

    def op_E7(self):
        self.a = self.rd_ind(self.r(1))

    def op_76(self):
        self.wr_ind(self.r(0), self.fetch())

    def op_77(self):
        self.wr_ind(self.r(1), self.fetch())
