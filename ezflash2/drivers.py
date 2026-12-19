"""Erase and program for every flash family EZClient knows, as EZClient's own classes do it.

Each driver sends the same USB traffic as the EZClient class for its family (docs/ezclient-models.md):
reset() puts the chips in read mode, erase(off) erases the erase unit holding byte offset off (EZClient's
wrapper: 256 KiB units), program(off, data) hands data to the writer firmware's program mode for the family
(command 0x02 with sub-mode 0x65-0x69; firmware/ezwriter.c). tests/test_drivers.py replays EZClient's
recorded traffic (tests/golden/host_ops*.json.gz, tools/ezsim/hostrec.py) against them.

The bus is reached through an object with w16(hw, v) (command 0x19), r16(hw) (command 0x1A),
cmd(bytes) (command pipe) and data(bytes) (data pipe). Offsets are bytes within the 32 MiB window."""
import time

from . import chips

UNIT = 0x40000          # EZClient erases in 256 KiB units
STATUS_TIMEOUT = 30.0


class FlashTimeout(Exception):
    pass


def _until(fn, what, timeout=STATUS_TIMEOUT):
    t = time.time()
    while not fn():
        if time.time() - t > timeout:
            raise FlashTimeout(what)


class Driver:
    family = None
    mode = None             # program sub-mode of command 0x02
    flag = None             # byte 5 of command 0x02, if sent
    program_align = 0x40    # bytes: one USB packet

    def __init__(self, bus):
        self.b = bus

    def w(self, hw, v):
        self.b.w16(hw, v)

    def r(self, hw):
        return self.b.r16(hw)

    # what an erase at off destroys, in bytes: (start, size)
    def erase_span(self, off):
        return off - off % UNIT, UNIT

    def wait_ready(self):
        pass

    def program_prepare(self):
        pass

    def program(self, off, data):
        if off % self.program_align or len(data) % 0x40 or not data:
            raise ValueError(f'{self.family}: program needs {self.program_align}-byte aligned offset, 64-byte length')
        self.program_prepare()
        self.wait_ready()
        hw = (off >> 1) & 0xFFFFFF
        p = [0x02, hw & 0xFF, (hw >> 8) & 0xFF, hw >> 16, self.mode]
        if self.flag is not None:
            p.append(self.flag)
        self.b.cmd(bytes(p))
        self.b.data(self.shuffle(data))
        self.program_done(hw, len(data))

    def shuffle(self, data):
        return data

    def program_done(self, hw, n):
        pass


class AMD(Driver):
    """Two AMD-type x16 chips interleaved halfword by halfword (the owner's EZ2 256M). Mode 0x66."""
    family = 'amd'
    mode = 0x66

    def reset(self):
        for a, v in ((0xAAA, 0xAA), (0xAAB, 0xAA), (0x554, 0x55), (0x555, 0x55), (0xAAA, 0xF0), (0xAAB, 0xF0)):
            self.w(a, v)

    def _toggle(self, hw):
        prev = [self.r(hw)]

        def done():
            v = self.r(hw)
            same = v == prev[0]
            prev[0] = v
            return same
        _until(done, f'erase at {hw:06X}')

    def erase(self, off):
        blk = (off >> 17) & 0xFE
        for b in (blk, blk + 1):
            hw = b << 16
            for a, v in ((0xAAA, 0xAA), (0x554, 0x55), (0xAAA, 0x80), (0xAAA, 0xAA), (0x554, 0x55), (hw, 0x30),
                         (0xAAB, 0xAA), (0x555, 0x55), (0xAAB, 0x80), (0xAAB, 0xAA), (0x555, 0x55), (hw + 1, 0x30)):
                self.w(a, v)
            self._toggle(hw)
            self._toggle(hw + 1)


class AMD1(AMD):
    """One AMD-type x16 chip (EZ2 128M+2M). Mode 0x68. Past 16 MiB EZClient erases the whole upper chip."""
    family = 'amd1'
    mode = 0x68

    def reset(self):
        for base in (0, 0x800000):
            for a, v in ((0x555, 0xAA), (0x2AA, 0x55), (0x555, 0xF0)):
                self.w(base + a, v)

    def erase_span(self, off):
        if (off >> 17) & 0xFE >= 0x7F:
            return 0x1000000, 0x1000000
        return off - off % UNIT, UNIT

    def erase(self, off):
        blk = (off >> 17) & 0xFE
        if blk < 0x7F:
            for hw in range(blk << 16, (blk << 16) + 0x20000, 0x8000):
                for a, v in ((0x555, 0xAA), (0x2AA, 0x55), (0x555, 0x80), (0x555, 0xAA), (0x2AA, 0x55), (hw, 0x30)):
                    self.w(a, v)
                self._toggle(hw)
        else:
            for a, v in ((0x555, 0xAA), (0x2AA, 0x55), (0x555, 0x80), (0x555, 0xAA), (0x2AA, 0x55), (0x555, 0x10)):
                self.w(0x800000 + a, v)
            self._toggle(0x800000)

    def program(self, off, data):
        if off % 0x40 or len(data) % 0x40 or not data:
            raise ValueError('amd1: program needs 64-byte aligned offset and length')
        hw = (off >> 1) & 0xFFFFFF
        hi = hw >> 16
        self.b.cmd(bytes([0x02, hw & 0xFF, (hw >> 8) & 0xFF, hi, 0x68] + [hi] * 0x27).ljust(0x40, b'\0'))
        self.b.data(data)


class Intel(Driver):
    """Two Intel StrataFlash J3 chips interleaved (28F128J3 / 28F640J3). Mode 0x65 (write buffer)."""
    family = 'intel'
    mode = 0x65

    def reset(self):
        self.w(0, 0xFF)
        self.w(1, 0xFF)

    def status(self):
        self.w(0, 0x70)
        hi = self.r(0) & 0xFF
        self.w(1, 0x70)
        return hi << 8 | self.r(1) & 0xFF

    def wait_ready(self):
        _until(lambda: self.status() == 0x8080, 'status')

    def erase(self, off):
        self.wait_ready()
        hw = ((off >> 17) & 0xFE) << 16
        for a in (hw, hw + 1):
            self.w(a, 0x20)
            self.w(a, 0xD0)

    def program_done(self, hw, n):
        if hw + n // 2 == 0x1000000:        # EZClient confirms the chips' last buffer, in the class and again
            for _ in range(2):              # in its wrapper
                self.w(0, 0xD0)
                self.w(1, 0xD0)


class FourChip(Driver):
    """Four Intel-command-set chips interleaved halfword by halfword: Sharp (word program, mode 0x67) and
    ST (1 KiB pages, mode 0x69 + 0x5A). The last 256 KiB holds eight 32 KiB parameter blocks."""
    second = 0xC00000           # where the status of the second bank is read

    def reset(self):
        for base in self.reset_banks:
            for i in range(4):
                self.w(base + i, 0xFF)
        self.reset_extra()

    def reset_extra(self):
        pass

    def clear_status(self):
        for base in (0, self.second):
            for i in range(4):
                self.w(base + i, 0x50)

    def _ready(self, base):
        ok = True
        for i in range(4):
            self.w(base + i, 0x70)
            ok = (self.r(base + i) & 0x80) == 0x80 and ok
        return ok

    def status_ok(self):
        return self._ready(0)

    def wait_ready(self):
        _until(self.status_ok, 'status')

    def program_prepare(self):
        self.clear_status()

    def erase_pre(self):
        self.clear_status()

    def _erase_at(self, hw):
        for i in range(4):
            self.w(hw + i, 0x20)
            self.w(hw + i, 0xD0)

        def done():
            ok = True
            for i in range(4):
                ok = (self.r(hw + i) & 0xFF) in (0x80, 0xA0) and ok
            return ok
        _until(done, f'erase at {hw:06X}')

    def erase(self, off):
        blk = (off >> 17) & 0xFE
        self.erase_pre()
        if blk > 0xFD:
            for hw in range(0xFE0000, 0x1000000, 0x4000):
                self._erase_at(hw)
        else:
            self._erase_at(blk << 16)


class Sharp(FourChip):
    family = 'sharp'
    mode = 0x67
    reset_banks = (0, 0xC00000, 0x410000)

    def status_ok(self):
        a = self._ready(0)
        return self._ready(self.second) and a

    def erase_pre(self):
        self.clear_status()
        self.wait_ready()


class ST(FourChip):
    family = 'st'
    mode = 0x69
    flag = 0x5A
    program_align = 0x400   # the firmware programs whole 1 KiB pages (16 packets) in this mode
    reset_banks = (0,)

    def reset_extra(self):
        for a, v in ((0x111111, 0xF0F0), (0x987654, 0x5354), (0x12345, 0x9413), (0x987654, 0x5354),
                     (0x12345, 0x9413), (0x709394, 0), (0x111111, 0xF0F0)):
            self.w(a, v)


def _board_reg(w, reg, v):
    for a, d in ((0xFF0000, 0xD2FF), (0, 0x15FF), (0x10000, 0xD2FF), (0x20000, 0x15FF), (reg, v), (0xFE0000, 0x15FF)):
        w(a, d)


class EON(Driver):
    """Four EON chips selected by halfword address bits 12-13 (chips at 0, 0x1000, 0x2000, 0x3000). Mode 0x69
    without the 0x5A flag; EZClient deals each 32 KiB buffer out in quarters, one per chip, and sends all
    32 KiB. Erase units of 256 KiB, except the boot sectors (eight 32 KiB steps) at the ends of each chip."""
    family = 'eon'
    mode = 0x69
    program_align = 0x8000
    reset_hi = 0x800000
    boot_blocks = (0x00, 0xFE)

    def __init__(self, bus):
        super().__init__(bus)
        self.prepared = False

    def reset(self):
        for base in (0, self.reset_hi):
            for c in range(4):
                self.w(base + c * 0x1000, 0xFF)
        _board_reg(self.w, 0xD20000, 0xE2FF)
        self.prepared = False           # EZClient's reset clears it: the next program sets 0x150000 again

    def status_ok(self):
        for c in range(4):
            self.w(c * 0x1000, 0x70)
        return all(self.r(c * 0x1000) == 0x80 for c in range(4))

    def wait_ready(self):
        _until(self.status_ok, 'status')

    def program_prepare(self):
        if not self.prepared:
            _board_reg(self.w, 0x150000, 0xE2FF)
            self.prepared = True

    def shuffle(self, data):
        buf = bytes(data).ljust(0x8000, b'\xff')
        out = bytearray(0x8000)
        for i in range(0x1000):
            for c in range(4):
                out[8 * i + 2 * c:8 * i + 2 * c + 2] = buf[c * 0x2000 + 2 * i:c * 0x2000 + 2 * i + 2]
        return bytes(out[:len(data)])

    def program(self, off, data):
        if off % 0x8000 or len(data) != 0x8000:
            raise ValueError('eon: program needs whole 32 KiB buffers')
        super().program(off, data)

    def _erase_at(self, hw):
        for c in range(4):
            self.w(hw + c * 0x1000, 0x20)
        for c in range(4):
            self.w(hw + c * 0x1000, 0xD0)

        def done():
            v = [self.r(hw + c * 0x1000) for c in range(4)]
            return v[0] == 0x80 and all(x == v[0] for x in v)
        _until(done, f'erase at {hw:06X}')

    def is_boot(self, blk):
        return (blk & 0xFF) in self.boot_blocks

    def erase(self, off):
        blk = (off >> 17) & 0x1FE
        self.wait_ready()
        base = (blk & 0xFF) << 16
        if self.is_boot(blk):
            for hw in range(base, base + 0x20000, 0x4000):
                self._erase_at(hw)
        else:
            self._erase_at(base)


class EON20(EON):
    boot_blocks = (0x7E, 0xFE)


class EON21(EON):
    reset_hi = 0xF80000

    def is_boot(self, blk):
        return blk in (0, 0x1FE)


DRIVERS = {'amd': AMD, 'amd1': AMD1, 'intel': Intel, 'sharp': Sharp, 'st': ST}
EON_BY_ID = {0x1C201C20: EON20, 0x1C2A1C2A: EON20, 0x1C211C21: EON21, 0x1C391C39: EON21}


def for_id(ident, bus):
    """The driver for an ID from chips.identify(), or None."""
    fam = chips.family(ident)[0]
    if fam == 'eon':
        return EON_BY_ID.get(ident, EON)(bus)
    cls = DRIVERS.get(fam)
    return cls(bus) if cls else None
