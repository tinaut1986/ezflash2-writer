"""The EZ-Writer board in software: an 8051 running a writer firmware image (the original one from
ezwinit.sys, or ours from firmware/), its USB endpoints, and the GBA cart bus wired to an ezsim.Cart.

FirmwareWriter has the same bulk_read / bulk_write interface as ezsim.Writer, so the emulated EZClient
(ezemu.py) or our app can talk to the real firmware code against any simulated flash family.

Cart bus (port C bits, as firmware/ezwriter.c names them): b0 /WR, b1 /RD, b2 /CS, b3 /CS2,
b4 buffer direction (1 = towards the cart), b5 strobe OUTA into the A16-A23 latch.
"""
from em8051 import CPU, EXIF

OUTA, OUTB, OUTC, PINSA, PINSB, EXTBUS = 0x7F96, 0x7F97, 0x7F98, 0x7F99, 0x7F9A, 0xFFFF
IVEC, IN07IRQ, OUT07IRQ, USBIRQ, IN07IEN, OUT07IEN, USBIEN = 0x7FA8, 0x7FA9, 0x7FAA, 0x7FAB, 0x7FAC, 0x7FAD, 0x7FAE
INBUF = {0: 0x7F00, 1: 0x7E80, 2: 0x7E00, 3: 0x7D80, 4: 0x7D00}
OUTBUF = {0: 0x7EC0, 1: 0x7E40, 2: 0x7DC0, 3: 0x7D40, 4: 0x7CC0}
PIPE_OUT = {3: 4, 1: 2}            # EZClient pipe -> OUT endpoint
PIPE_IN = {8: 2, 10: 4}            # EZClient pipe -> IN endpoint


def load_hex(path):
    m = bytearray(0x10000)
    for line in open(path):
        b = bytes.fromhex(line.strip()[1:])
        if b and b[3] == 0:
            a = (b[1] << 8) | b[2]
            m[a:a + b[0]] = b[4:4 + b[0]]
    return m


class Bus:
    def __init__(self, cart, log):
        self.cart = cart
        self.log = log
        self.outa = self.outb = 0
        self.c = 0xFF
        self.latch = 0
        self.addr = 0
        self.pins = (0, 0)
        self.sram = bytearray(b'\xff' * 0x10000)
        self.sram_addr = 0
        self.trace = False

    def inc(self):
        self.addr = (self.addr & ~0xFFFF) | ((self.addr + 1) & 0xFFFF)

    def set_c(self, n):
        o, self.c = self.c, n
        fell = o & ~n
        rose = ~o & n
        if rose & 0x20:
            self.latch = self.outa
        if fell & 0x04:
            self.addr = (self.latch << 16) | (self.outb << 8) | self.outa
        if fell & 0x08:
            self.sram_addr = (self.outb << 8) | self.outa
        cs, cs2 = not (o & 0x04), not (o & 0x08)
        if rose & 0x01:
            if cs:
                v = (self.outb << 8) | self.outa
                if self.trace:
                    self.log(f'  W {self.addr:06X} = {v:04X}')
                self.cart.write(self.addr, v, self.log)
                self.inc()
            elif cs2:
                self.sram[self.sram_addr] = self.latch
        if fell & 0x02 and not (n & 0x04):
            v = self.cart.read(self.addr)
            if self.trace:
                self.log(f'  R {self.addr:06X} -> {v:04X}')
            self.pins = (v & 0xFF, v >> 8)
        if rose & 0x02 and cs:
            self.inc()

    def extbus(self):
        return self.sram[self.sram_addr] if not (self.c & 0x08) else 0xFF


class FirmwareWriter:
    def __init__(self, cart, log, hexfile, boot_steps=400_000):
        self.log = log
        self.bus = Bus(cart, log)
        self.cpu = cpu = CPU(self.xread, self.xwrite)
        cpu.x[:] = load_hex(hexfile)
        cpu.irq_vector = self.vector
        cpu.on_reti = self.reflag
        self.out_q = {2: [], 4: []}     # packets waiting for the firmware
        self.out_own = {2: False, 4: False}     # the firmware holds a packet in OUTnBUF
        self.out_armed = {2: True, 4: True}
        self.out_len = {2: 0, 4: 0}
        self.in_q = {2: [], 4: []}      # packets the firmware has sent
        self.run(boot_steps)

    # ---------- USB / IRQ ----------
    def pending(self):
        x = self.cpu.x
        p = []
        u = x[USBIRQ] & x[USBIEN]
        p += [i for i in range(5) if u >> i & 1]
        ii = x[IN07IRQ] & x[IN07IEN]
        oo = x[OUT07IRQ] & x[OUT07IEN]
        for n in range(8):
            if ii >> n & 1:
                p.append(6 + 2 * n)
            if oo >> n & 1:
                p.append(7 + 2 * n)
        return sorted(p)

    def vector(self):
        p = self.pending()
        if not p:
            return None
        self.ivec = p[0] * 4
        return (self.cpu.x[0x44] << 8) | self.ivec     # LJMP at 0x43 with autovectoring

    def reflag(self):
        if self.pending():
            self.cpu.sfr[EXIF] |= 0x10

    def raise_irq(self, reg, bit):
        self.cpu.x[reg] |= 1 << bit
        self.cpu.sfr[EXIF] |= 0x10

    def deliver(self, ep):
        if self.out_armed[ep] and not self.out_own[ep] and self.out_q[ep]:
            data = self.out_q[ep].pop(0)
            self.cpu.x[OUTBUF[ep]:OUTBUF[ep] + len(data)] = data
            self.out_len[ep] = len(data)
            self.out_own[ep] = True
            self.raise_irq(OUT07IRQ, ep)

    # ---------- xdata hooks ----------
    def xread(self, a):
        if a == PINSA:
            return self.bus.pins[0]
        if a == PINSB:
            return self.bus.pins[1]
        if a == EXTBUS:
            return self.bus.extbus()
        if a == IVEC:
            p = self.pending()
            return p[0] * 4 if p else 0
        if 0x7FB4 <= a <= 0x7FC3 and not (a & 1):          # INnCS: busy when its queue is full
            n = (a - 0x7FB4) // 2
            q = self.in_q.get(n, [])
            return (self.cpu.x[a] & 1) | (2 if len(q) >= 2 else 0)
        if 0x7FC4 <= a <= 0x7FD3 and not (a & 1):          # OUTnCS: busy while waiting for the host
            n = (a - 0x7FC4) // 2
            return (self.cpu.x[a] & 1) | (0 if self.out_own.get(n) else 2)
        if 0x7FC5 <= a <= 0x7FD3 and (a & 1):
            n = (a - 0x7FC5) // 2
            return self.out_len.get(n, 0)
        return None

    def xwrite(self, a, v):
        if a == OUTA:
            self.bus.outa = v
        elif a == OUTB:
            self.bus.outb = v
        elif a == OUTC:
            self.bus.set_c(v)
        elif a in (IN07IRQ, OUT07IRQ, USBIRQ):
            self.cpu.x[a] &= ~v & 0xFF
            return True
        elif 0x7FB5 <= a <= 0x7FC3 and (a & 1):            # INnBC: a packet for the host
            n = (a - 0x7FB5) // 2
            if n in self.in_q:
                b = INBUF[n]
                self.in_q[n].append(bytes(self.cpu.x[b:b + v]))
        elif 0x7FC5 <= a <= 0x7FD3 and (a & 1):            # OUTnBC: buffer given back to USB
            n = (a - 0x7FC5) // 2
            if n in self.out_own:
                self.out_own[n] = False
                self.out_armed[n] = True
                self.deliver(n)
            return True
        return False

    # ---------- running ----------
    def run(self, steps):
        cpu = self.cpu
        for _ in range(steps):
            cpu.step()

    def run_until(self, cond, limit=20_000_000, chunk=2000):
        n = 0
        while not cond():
            self.run(chunk)
            n += chunk
            if n >= limit:
                self.log(f'FW: timeout (pc {self.cpu.pc:04X})')
                return False
        return True

    # ---------- the ezsim.Writer interface ----------
    def bulk_write(self, pipe, data):
        ep = PIPE_OUT.get(pipe)
        if ep is None:
            self.log(f'FW: write to pipe {pipe}')
            return
        for i in range(0, len(data), 64):
            self.out_q[ep].append(bytes(data[i:i + 64]))
            self.deliver(ep)
            self.run_until(lambda: not self.out_q[ep] and not self.out_own[ep], limit=3_000_000)
        self.run(20_000)

    def bulk_read(self, pipe, n):
        ep = PIPE_IN.get(pipe)
        out = b''
        while len(out) < n:
            if not self.run_until(lambda: self.in_q[ep], limit=2_000_000):
                break
            out += self.in_q[ep].pop(0)
            self.raise_irq(IN07IRQ, ep)
        return out[:n].ljust(n, b'\0')
