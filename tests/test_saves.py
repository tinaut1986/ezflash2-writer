"""Offline test of the save export/import helpers (ezflash2/saves.py). Run: python -m pytest tests/test_saves.py"""
import pathlib
import random
import sys
from types import SimpleNamespace as It
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from ezflash2 import saves  # noqa: E402


def test_saves():
    items = [It(save_units=0, is_gap=False),            # loader
             It(save_units=8, is_gap=False),            # SRAM 32 KiB
             It(save_units=16, is_gap=True),            # gap: keeps its save area
             It(save_units=32, is_gap=False),           # FLASH1M
             It(save_units=0, is_gap=False)]            # no save
    assert saves.save_area(items, 1) == (0, 0x8000)
    assert saves.save_area(items, 3) == (24 * 0x1000, 0x20000)
    assert saves.save_area(items, 4)[1] == 0
    sram = bytes(range(256)) * 1024
    assert saves.export_bytes(sram, items, 3) == sram[0x18000:0x38000]
    for bad in (0, 4):
        try:
            saves.export_bytes(sram, items, bad)
            raise AssertionError('accepted', bad)
        except saves.SaveFileError:
            pass
    # import: smaller is padded with FF, larger only if the rest is empty
    assert saves.fit_import(b'\x01' * 512, 0x2000) == b'\x01' * 512 + b'\xff' * (0x2000 - 512)
    assert saves.fit_import(b'\x02' * 0x8000 + b'\x00' * 0x8000, 0x8000) == b'\x02' * 0x8000
    assert saves.fit_import(b'\x02' * 0x8000 + b'\xff' * 0x8000, 0x8000) == b'\x02' * 0x8000
    for data, size in ((b'\x02' * 0x8001, 0x8000), (b'', 0x8000), (b'\x02', 0)):
        try:
            saves.fit_import(data, size)
            raise AssertionError('accepted', len(data), size)
        except saves.SaveFileError:
            pass
    # save state and battery check: noise reads as random, blank as empty
    noise = random.Random(1).randbytes(0x40000)
    sram = bytearray(b'\xff' * 0x40000)
    sram[0:0x800] = b'\x00' * 0x400 + bytes(range(256)) * 4          # game 1: a real-looking save
    sram[24 * 0x1000:56 * 0x1000] = noise[:0x20000]                    # game 3: noise
    assert saves.save_state(sram, items, 1) == 'data'
    assert saves.save_state(sram, items, 3) == 'random'
    assert saves.save_state(sram, items, 4) == 'none'
    assert saves.save_state(b'\x00' * 0x40000, items, 1) == 'empty'
    assert saves.save_state(b'\x00' * 0x1000, items, 3) == 'none'     # beyond a short read
    assert not saves.battery_flat(bytes(sram))
    assert saves.battery_flat(noise)
    assert not saves.battery_flat(b'\xff' * 0x40000)
