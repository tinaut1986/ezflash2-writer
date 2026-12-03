"""Offline test: a FLASH1M game patched by EZClient keeps its save position in its code (savepatch.py);
removing a game with a save before it must move that position with the save.
Run: python -m pytest tests/test_savepatch.py --cart cart.bin   (an image where some game after item 1 has the patch)"""
import pathlib
import sys
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from ezflash2 import remove, savepatch  # noqa: E402
from ezflash2.cart import items_from_image  # noqa: E402



def check(cond, msg):
    if not cond:
        raise AssertionError(msg)
    print('ok:', msg)


def test_savepatch_on_cart(cart_image):
    img = cart_image
    items = items_from_image(img)
    units = [img[x.offset + 0xBA] for x in items]
    patched = [k for k, x in enumerate(items) if k > 1 and savepatch.base_sites(img[x.offset:x.offset + x.size])]
    check(patched, f'a patched game after item 1: {[items[k].title for k in patched]}')
    k = patched[0]
    rom = img[items[k].offset:items[k].offset + items[k].size]
    check(savepatch.save_base(rom) == sum(units[1:k]), f'its base ({savepatch.save_base(rom)}) is its save offset')

    # remove item 1 (has a save): the patched game's base drops by item 1's save size
    sram = bytes(range(256)) * 1024
    r = remove.compose(img, items, 1, None, sram)
    new_items = items_from_image(r.image)
    x = new_items[k - 1]
    new_rom = r.image[x.offset:x.offset + x.size]
    check(savepatch.save_base(new_rom) == sum(units[1:k]) - units[1], f'base moved to {savepatch.save_base(new_rom)}')
    diff = [o for o in range(len(new_rom)) if new_rom[o] != rom[o]]
    check(diff == savepatch.base_sites(rom), f'only the base bytes changed in the game ({len(diff)})')

    # a base that does not match the list is refused
    bad = bytearray(img)
    for s in savepatch.base_sites(rom):
        bad[items[k].offset + s] = 0x33
    try:
        remove.compose(bytes(bad), items, 1, None, sram)
        check(False, 'mismatch refused')
    except savepatch.SavePatchError as e:
        check(True, f'mismatch refused: {e}')

    # removing a game without a save after... nothing to move
    check(savepatch.save_base(img[items[1].offset:items[1].offset + items[1].size]) is None, 'item 1 has no patch')
