"""Record EZClient's host-side USB traffic for each family's erase and program at many offsets, with the
fast writer model (ezsim.Writer: no firmware emulation; program data is only logged).

    py hostrec.py EZClient.exe out.json.gz [family ...]
For each family: reset, and through the classes' own wrappers (+0x30 erase at a byte offset, +0x24
program at a byte offset) at the offsets in ERASES / PROGRAMS. tests/test_drivers.py replays it."""
import gzip, json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ezsim
from ezemu import EZEmu
from families import FAMILIES

ERASES = list(range(0, 0x4000000, 0x40000)) if os.environ.get("ALL") else [0, 0x40000, 0x80000, 0xFC0000, 0x1000000, 0x1040000, 0x1F80000, 0x1FC0000, 0x2000000, 0x3FC0000]
PROGRAMS = [(0, 0x400), (0x40, 0x40), (0x400, 0x800), (0x8000, 0x8000), (0xFFFC00, 0x400), (0x1000000, 0x400),
            (0x1FFFC00, 0x400), (0x2000000, 0x400)]


def run(exe, name):
    want, vt, ctor, f, desc = FAMILIES[name]
    log = []
    cart = ezsim.Cart(dict(f), b'\xff' * 0x2000000)
    wr = ezsim.Writer(cart, lambda s: None)
    usb = []
    bw, br = wr.bulk_write, wr.bulk_read

    def w(pipe, data):
        usb.append(['w', pipe, bytes(data).hex()])
        bw(pipe, data)

    def r(pipe, n):
        d = br(pipe, n)
        usb.append(['r', pipe, d.hex()])
        return d
    wr.bulk_write, wr.bulk_read = w, r
    emu = EZEmu(exe, wr, lambda s: None)
    dev = emu.alloc(0x3460)
    emu.call(ctor, this=dev)
    if not emu.u32(dev + 0x3438):
        emu.w32(dev + 0x3438, emu.alloc(0x20))
    hp = emu.alloc(4)
    emu.call(0x422830, this=dev, args=[hp])
    m = lambda slot: emu.u32(vt + slot)
    buf = emu.alloc(0x8000)
    emu.uc.mem_write(buf, bytes((i * 7 + 3) & 0xFF for i in range(0x8000)))
    ops = []

    def op(label, fn):
        u0 = len(usb)
        for c in cart.chips:
            c.mode = 'read'
            c.cycle = []
        emu.failed = None
        res = fn()
        ops.append({'op': label, 'ret': res, 'failed': emu.failed, 'usb': usb[u0:]})
        if not os.environ.get('ALL'): print(f'  {name} {label}: {len(usb) - u0} usb {emu.failed or ""}', flush=True)
    op(['reset'], lambda: emu.call(m(0x1C), this=dev, args=[hp]))
    for off in ERASES:
        op(['erase', off], lambda: emu.call(m(0x30), this=dev, args=[hp, off]))
    for off, n in PROGRAMS:
        op(['program', off, n], lambda: emu.call(m(0x24), this=dev, args=[hp, off, buf, n]))
    return {'family': name, 'id': want, 'ops': ops}


def main():
    exe, out = sys.argv[1:3]
    res = {}
    for name in sys.argv[3:] or [n for n in FAMILIES if n != 'ezlink']:
        res[name] = run(exe, name)
    json.dump(res, gzip.open(out, 'wt'))


if __name__ == '__main__':
    main()
