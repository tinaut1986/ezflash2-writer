"""chips.identify() must send EZClient's probe sequence and reach the same ID, for every family: the
recorded traffic of EZClient (tests/golden, made by tools/ezsim/record.py) is replayed."""
import gzip
import json
import pathlib

import pytest

from ezflash2 import chips

GOLDEN = pathlib.Path(__file__).resolve().parent / 'golden'
NAMES = sorted(p.name[:-8] for p in GOLDEN.glob('*.json.gz') if not p.name.startswith('host_'))


class Replay:
    """Plays the writer: each bus access must be the next one EZClient made; reads give its answers."""

    def __init__(self, usb):
        self.usb = list(usb)
        self.i = 0

    def _next(self):
        d, pipe, hx = self.usb[self.i]
        self.i += 1
        return d, pipe, bytes.fromhex(hx)

    def w16(self, hw, v):
        d, pipe, p = self._next()
        assert (d, pipe, p[0]) == ('w', 3, 0x19), (self.i, d, pipe, p.hex())
        assert (p[1] | p[2] << 8 | p[3] << 16, p[4] | p[5] << 8) == (hw, v), (self.i, hex(hw), hex(v), p.hex())

    def r16(self, hw):
        d, pipe, p = self._next()
        assert (d, pipe, p[0]) == ('w', 3, 0x1A), (self.i, d, pipe, p.hex())
        assert p[1] | p[2] << 8 | p[3] << 16 == hw, (self.i, hex(hw), p.hex())
        d, pipe, r = self._next()
        assert (d, pipe) == ('r', 10)
        return r[0] | r[1] << 8


@pytest.mark.parametrize('name', NAMES)
def test_identify_like_ezclient(name):
    g = json.load(gzip.open(GOLDEN / (name + '.json.gz')))
    rec = g['ops']['identify']
    r = Replay(rec['usb'])
    got = chips.identify(r.w16, r.r16)
    assert got == g['id']
    assert r.i == len(r.usb), 'EZClient sent more'


def test_every_golden_id_has_a_family():
    for name in NAMES:
        g = json.load(gzip.open(GOLDEN / (name + '.json.gz')))
        if g['id'] != chips.UNKNOWN:
            assert chips.family(g['id'])[0], hex(g['id'])
