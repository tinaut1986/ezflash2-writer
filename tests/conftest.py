"""pytest setup. The tests need no writer and no data of anyone's: cartsim.py makes the carts they edit.

A few tests check things on real data and run only when given it:
  --cart IMAGE    a dump of a whole cart (test_gaps, test_remove, test_own_loader, test_savepatch)
  --roms FOLDER   a folder of GBA ROMs (test_save_patch_roms)
  --own-loader-out FILE   test_own_loader also writes its result there, for a look in an emulator
"""
import pathlib
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))


def pytest_addoption(parser):
    parser.addoption('--cart', help='a dump of a whole cart, for the tests that need a real one')
    parser.addoption('--roms', help='a folder of GBA ROMs, for test_save_patch_roms')
    parser.addoption('--own-loader-out', help='where test_own_loader writes its result')


@pytest.fixture
def cart_image(request):
    path = request.config.getoption('--cart')
    if not path:
        pytest.skip('needs a cart dump: --cart IMAGE')
    return pathlib.Path(path).read_bytes()


@pytest.fixture
def roms_dir(request):
    path = request.config.getoption('--roms')
    if not path:
        pytest.skip('needs a folder of ROMs: --roms FOLDER')
    return pathlib.Path(path)


@pytest.fixture
def own_loader_out(request):
    return request.config.getoption('--own-loader-out')


@pytest.fixture
def nor_flash(monkeypatch):
    """The editing code's flash writes go to the FakeCart, with NOR flash rules (cartsim.NorFlasher)."""
    from cartsim import NorFlasher
    from ezflash2 import addgame, flash
    monkeypatch.setattr(flash, 'Flasher', NorFlasher)
    monkeypatch.setattr(addgame, 'Flasher', NorFlasher)
