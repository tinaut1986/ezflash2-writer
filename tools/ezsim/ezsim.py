"""Simulated EZ-Writer + EZ-Flash cart for the original EZClient (through hook.c's fake driver).

Speaks the writer protocol of docs/protocol.md at the ezusb.sys IOCTL level and logs every cart bus access,
so what EZClient does with each flash family can be recorded. Usage: py ezsim.py <family> [image] > log
Families are in FAMILIES below. Only what EZClient needs is modelled; anything unknown is logged."""
import socket
import struct
import sys
import time

BULK_WRITE, BULK_READ = 0x222051, 0x22204E
PAGE_HW = 0x4000                     # 32 KiB in halfwords


class Chip:
    """One x16 NOR flash chip, seen through the cart bus as every other halfword."""

    def __init__(self, fam, data):
        self.fam = fam
        self.data = data            # bytearray of this chip's words, little endian
        self.mode = 'read'
        self.cycle = []             # AMD unlock state
        self.buf = None

    def word(self, w):
        w %= len(self.data) // 2
        return self.data[2 * w] | self.data[2 * w + 1] << 8

    def read(self, w):
        f = self.fam
        if self.mode == 'id':
            return f['id'].get(w & 0xFF, 0x0000)
        if self.mode == 'cfi':
            return f.get('cfi', {}).get(w & 0xFF, 0x0000)
        if self.mode in ('status', 'wbuf'):
            return 0x0080
        return self.word(w)

    def write(self, w, v, log):
        f = self.fam
        lo = v & 0xFF
        if f['cmd'] == 'amd':
            unlock = f['unlock']
            if self.buf is not None:
                self.buf_write(w, v, log)
                return
            if lo == 0xF0:
                self.mode, self.cycle = 'read', []
                return
            if lo == 0x98 and (w & 0xFF) == 0x55:
                self.mode = 'cfi'
                return
            if not self.cycle and (w & 0xFFF) == unlock[0] and lo == 0xAA:
                self.cycle = [0xAA]
                return
            if self.cycle == [0xAA] and (w & 0xFFF) == unlock[1] and lo == 0x55:
                self.cycle = [0xAA, 0x55]
                return
            if self.cycle == [0xAA, 0x55]:
                self.cycle = []
                if lo == 0x90:
                    self.mode = 'id'
                elif lo == 0xF0:
                    self.mode = 'read'
                elif lo == 0xA0:
                    self.cycle = ['prog']
                elif lo == 0x80:
                    self.cycle = ['erase1']
                elif lo == 0x25:
                    self.buf = {'start': w, 'count': None, 'data': {}}
                else:
                    log(f'    chip: unknown AMD command {lo:02X}')
                return
            if self.cycle == ['prog']:
                self.cycle = []
                self.program(w, v, log)
                return
            if self.cycle == ['erase1'] and lo == 0xAA:
                self.cycle = ['erase2']
                return
            if self.cycle == ['erase2'] and lo == 0x55:
                self.cycle = ['erase3']
                return
            if self.cycle == ['erase3'] and lo in (0x30, 0x10):
                self.cycle = []
                self.erase(w, lo == 0x10, log)
                return
            log(f'    chip: AMD write {v:04X} at word {w:X} ignored (state {self.cycle}, mode {self.mode})')
            self.cycle = []
        else:                                   # Intel / Sharp command set
            if self.mode == 'wbuf':             # write to buffer: count, data words, D0
                b = self.buf
                if b['count'] is None:
                    b['count'] = (v & 0xFF) + 1
                elif len(b['data']) < b['count']:
                    b['data'][w] = v
                else:
                    self.mode, self.buf = 'status', None
                    if lo == 0xD0:
                        for a, d in b['data'].items():
                            self.program(a, d, None)
                        log(f'    chip: buffer program {len(b["data"])} words from {min(b["data"]):X}')
                    else:
                        log(f'    chip: buffer program aborted with {v:04X}')
                return
            if self.mode == 'page':             # ST-type page program: 0x41, words, 0x0E, 0xD0
                b = self.buf
                if b['state'] == 'data' and len(b['data']) < self.fam.get('page_words', 32):
                    b['data'][w] = v
                elif b['state'] == 'data' and lo == 0x0E:
                    b['state'] = 'confirm'
                elif b['state'] == 'confirm' and lo == 0xD0:
                    for a, d in b['data'].items():
                        self.program(a, d, None)
                    log(f'    chip: page program {len(b["data"])} words from {min(b["data"]):X}')
                    self.mode, self.buf = 'status', None
                else:
                    log(f'    chip: page program aborted with {v:04X} ({b["state"]}, {len(b["data"])} words)')
                    self.mode, self.buf = 'status', None
                return
            if self.mode == 'prog':
                self.mode = 'status'
                self.program(w, v, log)
                return
            if self.mode == 'erase':
                self.mode = 'status'
                if lo == 0xD0:
                    self.erase(w, False, log)
                return
            if lo == 0xFF:
                self.mode = 'read'
            elif lo == 0x90:
                self.mode = 'id'
            elif lo == 0x98:
                self.mode = 'cfi'
            elif lo in (0x70,):
                self.mode = 'status'
            elif lo == 0x50:
                pass
            elif lo in (0x40, 0x10):
                self.mode = 'prog'
            elif lo == 0x20:
                self.mode = 'erase'
            elif lo == 0x41 and self.fam.get('page_words'):
                self.mode, self.buf = 'page', {'state': 'data', 'data': {}}
            elif lo == 0xE8:
                self.mode, self.buf = 'wbuf', {'count': None, 'data': {}}
            else:
                log(f'    chip: Intel command {lo:02X} at word {w:X}')

    def buf_write(self, w, v, log):
        b = self.buf
        if b['count'] is None:
            b['count'] = (v & 0xFFFF) + 1
            return
        if len(b['data']) < b['count']:
            b['data'][w] = v
            return
        if (v & 0xFF) == 0x29:
            for a, d in b['data'].items():
                self.program(a, d, None)
            log(f'    chip: buffer program {len(b["data"])} words from {min(b["data"]):X}')
        else:
            log(f'    chip: buffer program aborted with {v:04X}')
        self.buf = None

    def program(self, w, v, log):
        w %= len(self.data) // 2
        old = self.word(w)
        new = old & v
        if new != v and log:
            log(f'    chip: PROGRAM 0->1 at word {w:X}: {old:04X} -> {v:04X}')
        self.data[2 * w] = new & 0xFF
        self.data[2 * w + 1] = new >> 8
        if log:
            log(f'    chip: program word {w:X} = {v:04X}')

    def erase(self, w, chip_erase, log):
        size = self.fam['block_words']
        start = 0 if chip_erase else (w % (len(self.data) // 2)) // size * size
        end = len(self.data) // 2 if chip_erase else start + size
        self.data[2 * start:2 * end] = b'\xff' * (2 * (end - start))
        log(f'    chip: ERASE words {start:X}-{end - 1:X}')


FAMILIES = {
    # the owner's cart (EZ2 256M): two AMD-type chips, IDs read at words 0x0E/0x0F
    'amd': {'cmd': 'amd', 'unlock': (0x555, 0x2AA), 'block_words': 0x8000,     # 64 KiB sectors: 128 KiB over 2
            'id': {0: 0x0001, 1: 0x227E, 0x0E: 0x2212, 0x0F: 0x2200},
            'cfi': {0x10: 0x51, 0x11: 0x52, 0x12: 0x59}},
    # Intel StrataFlash J3 (28F640J3 = 0x17, 28F128J3 = 0x18): no unlock cycles, 0x90 at any address
    'intel128': {'cmd': 'intel', 'block_words': 0x10000, 'id': {0: 0x0089, 1: 0x0018},
                 'cfi': {0x10: 0x51, 0x11: 0x52, 0x12: 0x59}},
    'intel64': {'cmd': 'intel', 'block_words': 0x10000, 'id': {0: 0x0089, 1: 0x0017},
                'cfi': {0x10: 0x51, 0x11: 0x52, 0x12: 0x59}},
    # a chip that answers nothing: reads always give the array
    'dead': {'cmd': 'none', 'block_words': 0x10000, 'id': {}},
}


class Cart:
    def __init__(self, fam, image):
        self.fam = fam
        n = self.n = fam.get('chips', 2)            # chips interleaved halfword by halfword
        img = bytearray(image)
        parts = [bytearray() for _ in range(n)]
        for i in range(0, len(img), 2 * n):
            for k in range(n):
                parts[k] += img[i + 2 * k:i + 2 * k + 2]
        self.chips = [Chip(fam, p) for p in parts]
        self.recent = []
        self.window = 0
        self.flashcmd = False
        self.regs = {}

    def phys(self, hw):
        return hw + self.window * PAGE_HW if hw < 0x1000000 else hw

    def read(self, hw):
        idmap = self.fam.get('idmap')
        if idmap is not None and self.chips[0].mode == 'id':
            return idmap.get(hw, 0x0000)
        p = self.phys(hw) % (self.n * len(self.chips[0].data) // 2)
        return self.chips[p % self.n].read(p // self.n)

    def write(self, hw, v, log):
        self.recent = (self.recent + [(hw, v)])[-6:]
        r = self.recent
        if len(r) == 6 and [x for x, _ in r[:4]] == [0xFF0000, 0, 0x10000, 0x20000] and r[5][0] == 0xFE0000:
            reg, val = r[4]
            self.regs[reg] = val
            log(f'  REG {0x08000000 + 2 * reg:08X} = {val:04X}')
            if reg == 0xC40000:
                self.window = val
            if reg == 0xE20000:
                self.flashcmd = val == 0x15FF
            self.recent = []
            return
        if self.fam['cmd'] != 'none' and (self.flashcmd or self.fam['cmd'] == 'intel'):
            p = self.phys(hw) % (self.n * len(self.chips[0].data) // 2)
            self.chips[p % self.n].write(p // self.n, v, log)


class Writer:
    def __init__(self, cart, log):
        self.cart = cart
        self.log = log
        self.stream = None          # ('rom', hw) or ('sram', addr)
        self.reply = b''
        self.pending = None
        self.sram = bytearray(b'\xff' * 0x10000)

    def command(self, p):
        c = p[0]
        log = self.log
        if c == 0x01:
            hw = p[1] | p[2] << 8 | p[3] << 16
            self.stream = ['rom', hw]
            log(f'  READ from {hw:06X} (GBA {0x08000000 + 2 * hw:08X})')
        elif c == 0x03:
            a = p[1] | p[2] << 8
            self.stream = ['sram', a]
            log(f'  SRAM read from {a:04X}')
        elif c == 0x04:
            self.pending = ['sram', p[1] | p[2] << 8]
            log(f'  SRAM write at {self.pending[1]:04X}')
        elif c in (0x05, 0x06):
            log(f'  session {"open" if c == 5 else "close"}')
        elif c == 0x19:
            hw = p[1] | p[2] << 8 | p[3] << 16
            v = p[4] | p[5] << 8
            log(f'  W {hw:06X} = {v:04X}')
            self.cart.write(hw, v, log)
        elif c == 0x1A:
            hw = p[1] | p[2] << 8 | p[3] << 16
            v = self.cart.read(hw)
            log(f'  R {hw:06X} -> {v:04X}')
            self.reply = struct.pack('<H', v) + b'\0' * 62
        elif c == 0x02:
            self.pending = ['flash', bytes(p[:8])]
            log(f'  FLASH-PROGRAM command {bytes(p[:8]).hex()}')
        else:
            log(f'  command {bytes(p[:8]).hex()} (not modelled)')

    def bulk_read(self, pipe, n):
        if pipe == 10:
            out, self.reply = self.reply[:n], b''
            return out.ljust(n, b'\0')
        if pipe == 8 and self.stream:
            kind, a = self.stream
            out = bytearray()
            if kind == 'rom':
                for i in range(n // 2):
                    out += struct.pack('<H', self.cart.read(a + i))
                self.stream[1] = a + n // 2
            else:
                out = self.sram[a:a + n]
                self.stream[1] = a + n
            return bytes(out)
        self.log(f'  bulk read pipe {pipe} n={n} with nothing to send')
        return b'\0' * n

    def bulk_write(self, pipe, data):
        if pipe == 3:
            self.command(data)
        elif pipe == 1 and self.pending:
            kind = self.pending[0]
            if kind == 'sram':
                a = self.pending[1]
                self.sram[a:a + len(data)] = data
                self.pending[1] = a + len(data)
            else:
                self.log(f'  flash data {len(data)} bytes: {data[:16].hex()}…')
        else:
            self.log(f'  bulk write pipe {pipe}: {data[:16].hex()}')


def main():
    fam = FAMILIES[sys.argv[1]]
    image = open(sys.argv[2], 'rb').read() if len(sys.argv) > 2 else b'\xff' * 0x2000000
    out = open(sys.argv[3], 'w', encoding='utf-8') if len(sys.argv) > 3 else sys.stdout
    t0 = time.time()

    def log(s):
        out.write(f'{time.time() - t0:8.3f} {s}\n')
        out.flush()

    w = Writer(Cart(fam, image), log)
    srv = socket.socket()
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(('127.0.0.1', 47321))
    srv.listen(1)
    log(f'listening, family {sys.argv[1]}')
    while True:
        conn, _ = srv.accept()
        log('EZClient connected')
        f = conn.makefile('rwb')
        try:
            while True:
                hdr = f.read(12)
                if len(hdr) < 12:
                    break
                code, inlen, outlen = struct.unpack('<III', hdr)
                if code == 0xFFFFFFFF:
                    log(f'NOTE {f.read(inlen).decode(errors="replace")}')
                    f.write(struct.pack('<II', 1, 0))
                    f.flush()
                    continue
                inb, outb = f.read(inlen), f.read(outlen)
                pipe = struct.unpack('<I', inb[:4])[0] if inlen >= 4 else None
                if code == BULK_WRITE:
                    w.bulk_write(pipe, outb)
                    reply, n = outb, outlen
                elif code == BULK_READ:
                    reply = w.bulk_read(pipe, outlen)
                    n = len(reply)
                else:
                    log(f'IOCTL {code:X} in={inb.hex()} outlen={outlen}')
                    reply, n = b'\0' * outlen, outlen
                f.write(struct.pack('<II', 1, n) + reply[:n])
                f.flush()
        except ConnectionError:
            pass
        log('EZClient disconnected')


if __name__ == '__main__':
    main()
