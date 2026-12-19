"""An EZLoader build whose password table pointer is not at 0x7308 (Clementis's cart: 0x7220): removing a game
must work. Uses his exported cart when it is around (not in the repo), else is skipped."""
import os
import pathlib

import pytest

from cartsim import FakeCart
from ezflash2 import draft, save

IMG = pathlib.Path(os.environ.get('CLEMENTIS_CART', r'C:/Users/Tinaut1986/AppData/Local/Temp/claude/s/413821614874/scratchpad/clementis/cl.gba'))


@pytest.mark.skipif(not IMG.is_file(), reason='needs the exported cart')
def test_remove_both_games(nor_flash):
    c = FakeCart(IMG.read_bytes())
    d = draft.Draft(c.items(), c.menu_names(len(c.items()) - 1))
    d.remove(1)
    d.remove(0)
    save.write(c, save.plan(c, d))
    assert [i.title for i in c.items()] == ['EZLoader']
