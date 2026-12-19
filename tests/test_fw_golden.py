"""Our writer firmware must drive the cart bus exactly as the original did for every flash family:
the recorded USB traffic of EZClient (tests/golden) is replayed into firmware/build/ezwriter.ihx running
in an 8051 emulator, and every bus write is compared. Slow (minutes): run with EZSIM=1."""
import os
import pathlib
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'tools' / 'ezsim'))
pytestmark = pytest.mark.skipif(not os.environ.get('EZSIM'), reason='slow: set EZSIM=1')

FAMILIES = ['amd', 'intel128', 'sharp', 'st20', 'eon2b', 'eon20', 'ez128m2m']


@pytest.mark.parametrize('family', FAMILIES)
def test_same_bus_writes(family):
    import fwcompare
    report = fwcompare.compare(str(ROOT / 'firmware' / 'build' / 'ezwriter.ihx'), family)
    bad = {op: r for op, r in report.items() if not r[0]}
    assert not bad, bad
