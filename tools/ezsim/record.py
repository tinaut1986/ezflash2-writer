"""Record what EZClient + the original writer firmware do for each family: the USB traffic (EZClient side)
and the cart bus (firmware side), for identify, reset, erase of block 0 and programming 4 KiB.

    py record.py EZClient.exe fw.hex outdir [family ...]
Writes outdir/<family>.json: {'id': ..., 'ops': {name: {'usb': [[dir, pipe, hex]], 'bus': [lines]}}}"""
import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ezsim
from chain import setup, reg
from families import FAMILIES


def record(exe, hexfile, name, nbytes=0x1000):
    want, vt, ctor, f, desc = FAMILIES[name]
    bus = []
    image = bytes(range(256)) * (0x2000000 // 256)
    cart, fw, emu, dev, hp = setup(exe, hexfile, dict(f), image, bus.append, ctor)
    usb = []
    bw, br = fw.bulk_write, fw.bulk_read

    def w(pipe, data):
        usb.append(['w', pipe, bytes(data).hex()])
        bw(pipe, data)

    def r(pipe, n):
        d = br(pipe, n)
        usb.append(['r', pipe, d.hex()])
        return d
    fw.bulk_write, fw.bulk_read = w, r
    fw.bus.trace = True
    m = lambda slot: emu.u32(vt + slot)
    data = bytes((i * 7 + 3) & 0xFF for i in range(nbytes))
    buf = emu.alloc(nbytes)
    emu.uc.mem_write(buf, data)
    ops = {}

    def op(label, fn):
        u0, b0 = len(usb), len(bus)
        res = fn()
        ops[label] = {'ret': res, 'failed': emu.failed, 'usb': usb[u0:], 'bus': bus[b0:]}
        return res
    op('open', lambda: (emu.call(0x4225B0, this=dev, args=[hp]), reg(emu, dev, hp, 0xE20000, 0x15FF))[0])
    ident = op('identify', lambda: emu.call(0x423830, this=dev, args=[hp]))
    if ctor:                                     # identify ran on the base vtable: put the class back
        emu.w32(dev, vt)
    op('reset', lambda: emu.call(m(0x1C), this=dev, args=[hp]))
    op('erase', lambda: emu.call(m(0x2C), this=dev, args=[hp, 0]))
    op('program', lambda: emu.call(m(0x20), this=dev, args=[hp, 0, buf, nbytes]))
    for c in cart.chips:
        c.mode = 'read'
    got = bytearray()
    for i in range(nbytes // 2):
        v = cart.read(i)
        got += bytes([v & 0xFF, v >> 8])
    return {'family': name, 'desc': desc, 'expected_id': want, 'id': ident,
            'programmed_ok': bytes(got) == data, 'ops': ops}


def main():
    exe, hexfile, out = sys.argv[1:4]
    os.makedirs(out, exist_ok=True)
    for name in sys.argv[4:] or FAMILIES:
        res = record(exe, hexfile, name)
        json.dump(res, open(os.path.join(out, name + '.json'), 'w'), indent=0)
        o = res['ops']
        print(f"{name:9s} id {res['id']:08X} (want {res['expected_id']:08X}) program ok {res['programmed_ok']}; "
              + ' '.join(f"{k}:{len(v['usb'])}usb/{len(v['bus'])}bus{'!' if v['failed'] else ''}" for k, v in o.items()),
              flush=True)


if __name__ == '__main__':
    main()
