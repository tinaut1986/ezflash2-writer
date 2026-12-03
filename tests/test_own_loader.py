"""Offline test: install the own loader as item 0 of a cart image, then gap edits without a password table.
Run: python -m pytest tests/test_own_loader.py --cart cart.bin [--own-loader-out out.gba]   (out.gba: the result, with game 1 turned into a gap,
for a look in an emulator)."""
import pathlib
import sys
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from ezflash2 import gaps, own_loader  # noqa: E402
from ezflash2.addgame import NAME_TABLE, NAME_TABLE_END  # noqa: E402
from ezflash2.cart import items_from_image  # noqa: E402

read = lambda img: (lambda off, n: bytes(img[off:off + n]))  # noqa: E731


def check(cond, msg):
    if not cond:
        raise AssertionError(msg)
    print('ok:', msg)


def test_own_loader_on_cart(cart_image, own_loader_out):
    base = cart_image
    items0 = items_from_image(base)
    p = own_loader.plan_install(read(base), items0)
    img = gaps.apply_to_image(base, p)
    it = items_from_image(img)
    h = img[:0xC0]
    check(own_loader.is_own(it[0]) and it[0].header_ok, 'item 0 is the own loader with a valid header')
    check((-sum(h[0xA0:0xBD]) - 0x19) & 0xFF == h[0xBD], 'GBA header checksum valid (the GBA boots it)')
    check(h[4:0xA0] == base[4:0xA0], 'Nintendo logo identical to the EZLoader one')
    check(h[0xB4] == 0x80 and h[0xBF] == 0x1B, 'loader flags kept')
    check([(x.offset, x.size) for x in it] == [(x.offset, x.size) for x in items0], 'no item moved')
    check(img[NAME_TABLE:NAME_TABLE_END] == base[NAME_TABLE:NAME_TABLE_END], 'name table kept at 0xFA00')
    check(img[items0[1].offset:] == base[items0[1].offset:], 'games untouched')
    check(p.blocks() == [0], 'only block 0 is rewritten')

    # gaps without a password table (pw_off None)
    pr = gaps.plan_remove(read(img), it, 1, None)
    img2 = gaps.apply_to_image(img, pr)
    it2 = items_from_image(img2)
    check([x.title for x in it2][1] == '(LIBRE)' and it2[2].offset == items0[2].offset, 'remove -> gap, nothing moves')
    check(all(off < 0x15BF0 or off >= 0x15BF0 + 0x200 for off in pr.patches if off != NAME_TABLE),
          'no password table write')
    if own_loader_out:
        pathlib.Path(own_loader_out).write_bytes(img2)
        print('wrote', own_loader_out)
