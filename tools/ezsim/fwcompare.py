"""Replay a family's recorded USB traffic into a writer firmware (ours by default) and compare the cart
writes with the ones the original firmware made. Reads are left out: polling loops may differ.

    py fwcompare.py fw.hex family [family ...]"""
import gzip, json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ezsim
from ezfw import FirmwareWriter
from families import FAMILIES

GOLDEN = os.path.join(os.path.dirname(__file__), '..', '..', 'tests', 'golden')


def writes(lines):
    return [l.strip() for l in lines if l.startswith('  W ') or l.startswith('  REG')]


def compare(hexfile, name):
    g = json.load(gzip.open(os.path.join(GOLDEN, name + '.json.gz')))
    f = FAMILIES[name][3]
    bus = []
    cart = ezsim.Cart(dict(f), bytes(range(256)) * (0x2000000 // 256))
    fw = FirmwareWriter(cart, bus.append, hexfile)
    fw.bus.trace = True
    report = {}
    for op, rec in g['ops'].items():
        b0 = len(bus)
        for d, pipe, hx in rec['usb']:
            if d == 'w':
                fw.bulk_write(pipe, bytes.fromhex(hx))
            else:
                fw.bulk_read(pipe, len(hx) // 2)
        want, got = writes(rec['bus']), writes(bus[b0:])
        same = want == got
        first = None
        if not same:
            first = next((i for i, (a, b) in enumerate(zip(want, got)) if a != b), min(len(want), len(got)))
        report[op] = (same, len(want), len(got), first,
                      want[first:first + 3] if first is not None else None, got[first:first + 3] if first is not None else None)
    return report


if __name__ == '__main__':
    hexfile = sys.argv[1]
    for name in sys.argv[2:] or FAMILIES:
        for op, (same, nw, ng, first, w, g) in compare(hexfile, name).items():
            print(f'{name:9s} {op:9s} {"same" if same else "DIFF"} writes {nw}/{ng}' +
                  ('' if same else f' at #{first}: want {w} got {g}'), flush=True)
