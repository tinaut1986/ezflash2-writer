"""End to end on every flash family the simulator models, without hardware: the app's own code (EZCart
detection, flash.Flasher through ezflash2.drivers, usbdev.Writer) drives OUR writer firmware
(firmware/build/ezwriter.ihx) running in an 8051 emulator, wired to a simulated cart of that family
(tools/ezsim). Erase, program, read back, and an erase unit rewritten around kept data. Slow: EZSIM=1."""
import os
import pathlib
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'tools' / 'ezsim'))
pytestmark = pytest.mark.skipif(not os.environ.get('EZSIM'), reason='slow: set EZSIM=1')

PIPES = {0x04: 3, 0x02: 1, 0x82: 8, 0x84: 10}
# simulator family -> the driver family the app must pick
FAMS = {'intel128': 'intel', 'intel64': 'intel', 'sharp': 'sharp', 'st20': 'st', 'st2a': 'st',
        'ez128m2m': 'amd1', 'amd': None}


class Dev:
    def __init__(self, fw):
        self.fw = fw

    def write(self, ep, data, timeout=None):
        self.fw.bulk_write(PIPES[ep], bytes(data))
        return len(data)

    def read(self, ep, n, timeout=None):
        return self.fw.bulk_read(PIPES[ep], n)


def make(family):
    import ezsim
    from ezfw import FirmwareWriter
    from families import FAMILIES
    from ezflash2 import usbdev
    f = dict(FAMILIES[family][3])
    image = bytearray(b'\xff' * 0x2000000)
    image[:0x100] = bytes(range(256))               # not a retail header: the EZ-Flash detection runs
    cart = ezsim.Cart(f, bytes(image))
    fw = FirmwareWriter(cart, lambda s: None, str(ROOT / 'firmware' / 'build' / 'ezwriter.ihx'))
    w = object.__new__(usbdev.Writer)
    w.dev, w.open_fw, w.product = Dev(fw), True, 'sim'
    w.release = lambda: None
    return w, cart


@pytest.mark.parametrize('family', sorted(FAMS))
def test_family_end_to_end(family):
    from ezflash2 import cart as cartmod
    from ezflash2 import flash
    w, sim = make(family)
    c = cartmod.EZCart(w)
    assert c.open(), c.diag
    assert (c.driver.family if c.driver else None) == FAMS[family], c.diag
    f = flash.Flasher(c)
    data = bytes((i * 13 + 5) & 0xFF for i in range(0x8000))
    base = 0x40000                                   # erase unit 1 (256 KiB), blocks 2 and 3
    f.write_mode()
    f.erase_block(base // flash.ERASE)
    f.read_mode()
    assert c.read(base, 0x8000) == b'\xff' * 0x8000
    f.write_mode()
    f.program(base, data)
    f.program(base + flash.ERASE + 0x400, data[:0x400])     # in the other block of the same unit
    f.read_mode()
    assert c.read(base, 0x8000) == data
    assert c.read(base + flash.ERASE + 0x400, 0x400) == data[:0x400]
    # rewrite the first block: the other block of the unit must survive
    new = bytes(reversed(data)) + b'\xff' * (flash.ERASE - 0x8000)
    flash.rewrite_block(c, base // flash.ERASE, new)
    f.read_mode()
    assert c.read(base, 0x8000) == new[:0x8000]
    assert c.read(base + flash.ERASE + 0x400, 0x400) == data[:0x400]
