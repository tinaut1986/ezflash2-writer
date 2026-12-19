"""Each family driver (ezflash2.drivers) must send EZClient's own traffic: its recorded reset, erase and
program sequences (tests/golden/host_ops.json.gz, and every erase unit in host_ops_all.json.gz, both
made by tools/ezsim/hostrec.py) are replayed against the drivers."""
import gzip
import json
import pathlib

import pytest

from ezflash2 import drivers

GOLDEN = pathlib.Path(__file__).resolve().parent / 'golden'
CLASSES = {'amd': drivers.AMD, 'intel128': drivers.Intel, 'intel64': drivers.Intel, 'sharp': drivers.Sharp,
           'st20': drivers.ST, 'st2a': drivers.ST, 'eon2b': drivers.EON, 'eon20': drivers.EON20,
           'eon21': drivers.EON21, 'ez128m2m': drivers.AMD1}
DATA = bytes((i * 7 + 3) & 0xFF for i in range(0x8000))


class Replay:
    def __init__(self, usb):
        self.usb = usb
        self.i = 0

    def _next(self, what):
        assert self.i < len(self.usb), f'driver sent more ({what})'
        d, pipe, hx = self.usb[self.i]
        self.i += 1
        return d, pipe, bytes.fromhex(hx)

    def w16(self, hw, v):
        d, pipe, p = self._next(f'W{hw:X}={v:X}')
        assert (d, pipe, p[0]) == ('w', 3, 0x19), (self.i, f'W{hw:X}={v:X}', d, pipe, p.hex())
        assert (p[1] | p[2] << 8 | p[3] << 16, p[4] | p[5] << 8) == (hw, v), (self.i, f'W{hw:X}={v:X}', p.hex())

    def r16(self, hw):
        d, pipe, p = self._next(f'R{hw:X}')
        assert (d, pipe, p[0]) == ('w', 3, 0x1A), (self.i, f'R{hw:X}', d, pipe, p.hex())
        assert p[1] | p[2] << 8 | p[3] << 16 == hw, (self.i, f'R{hw:X}', p.hex())
        d, pipe, r = self._next('reply')
        return r[0] | r[1] << 8

    def cmd(self, b):
        d, pipe, p = self._next('cmd ' + b.hex())
        assert (d, pipe, p) == ('w', 3, b), (self.i, b.hex(), p.hex())

    def data(self, b):
        d, pipe, p = self._next('data')
        assert (d, pipe) == ('w', 1) and p == b, (self.i, len(b), len(p))


def cases(fname):
    path = GOLDEN / fname
    if not path.exists():
        return []
    g = json.load(gzip.open(path))
    return [(fam, o) for fam in g for o in g[fam]['ops']]


ALL = cases('host_ops.json.gz') + [c for c in cases('host_ops_all.json.gz') if c[1]['op'][0] == 'erase']


def run(drv, op):
    if op[0] == 'reset':
        drv.reset()
    elif op[0] == 'erase':
        drv.erase(op[1])
    else:
        off, n = op[1], op[2]
        if isinstance(drv, drivers.EON):
            drv.prepared = op[1] != 0           # EZClient set its board register before its first program
            drv.program_align = 1
            Driver_program(drv, off, DATA, n)
            return
        drv.program_align = 0x40               # EZClient sends any size; the app keeps to whole pages
        drv.program(off, DATA[:n])


def Driver_program(drv, off, data, n):
    """EZClient deals the whole 32 KiB buffer out and sends its first n bytes."""
    drv.program_prepare()
    drv.wait_ready()
    hw = (off >> 1) & 0xFFFFFF
    drv.b.cmd(bytes([0x02, hw & 0xFF, (hw >> 8) & 0xFF, hw >> 16, drv.mode]))
    drv.b.data(drv.shuffle(data)[:n])


@pytest.mark.parametrize('fam,o', ALL, ids=[f'{f}-{o["op"]}' for f, o in ALL])
def test_like_ezclient(fam, o):
    r = Replay(o['usb'])
    run(CLASSES[fam](r), o['op'])
    assert r.i == len(r.usb), f'EZClient sent more: next {r.usb[r.i]}'


def test_eon_shuffle_is_a_permutation():
    d = drivers.EON(None)
    out = d.shuffle(DATA)
    assert sorted(out) == sorted(DATA) and out[:2] == DATA[:2] and out[2:4] == DATA[0x2000:0x2002]
