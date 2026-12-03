"""Offline tests of ezflash2.gaps (and compaction via remove.compose) on a cart image (no hardware).
Run: python -m pytest tests/test_gaps.py --cart cart.bin"""
import pathlib
import sys
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from ezflash2 import addgame, gaps, remove, savepatch  # noqa: E402
from ezflash2.addgame import NAME_TABLE, NAME_TABLE_END  # noqa: E402
from ezflash2.cart import items_from_image  # noqa: E402

PW = 0x15BF0


def reader(img):
    return lambda off, n: bytes(img[off:off + n])


def names(img):
    return [r[2:].decode() for r in gaps._records(img[NAME_TABLE:NAME_TABLE_END])]


def summary(img):
    return [(x.title, x.offset, x.size, x.header_ok) for x in items_from_image(img)]


def units(img, it):
    return img[it.offset + 0xBA]


def check(cond, msg):
    if not cond:
        raise AssertionError(msg)
    print('ok:', msg)


def test_gaps_on_cart(cart_image):
    base = cart_image
    items0 = items_from_image(base)
    t0 = [x.title for x in items0]
    print('start:', [(x.title, hex(x.offset), x.size) for x in items0], names(base))
    ff6, pkm = items0[1], items0[2]

    # 1. remove the first game: it becomes a gap, nothing after it moves
    p = gaps.plan_remove(reader(base), items0, 1, PW)
    img1 = gaps.apply_to_image(base, p)
    it1 = items_from_image(img1)
    check([x.title for x in it1] == ['EZLoader', '(LIBRE)'] + t0[2:], 'game 1 replaced by a gap')
    check([(x.offset, x.size) for x in it1] == [(x.offset, x.size) for x in items0], 'offsets and sizes unchanged')
    check(all(x.header_ok for x in it1), 'every header valid (gap included)')
    check(units(img1, it1[1]) == units(base, ff6), 'the gap keeps the save space')
    check(names(img1) == ['(libre)'] + names(base)[1:], 'menu name replaced')
    check(img1[PW:PW + 8] == b'\0' * 8, 'gap password cleared')
    check(p.blocks() == sorted({0, ff6.offset // 0x20000}), f'only blocks {p.blocks()} change')
    check(img1[pkm.offset:] == base[pkm.offset:], 'everything after the gap untouched')

    # 2. remove the game after the gap: one merged gap
    p2 = gaps.plan_remove(reader(img1), it1, 2, PW)
    img2 = gaps.apply_to_image(img1, p2)
    it2 = items_from_image(img2)
    check([x.title for x in it2] == ['EZLoader', '(LIBRE)'] + t0[3:], 'neighbouring gaps merged')
    check(it2[1].size == ff6.size + pkm.size and units(img2, it2[1]) == units(base, ff6) + units(base, pkm),
          'merged gap covers both games and both saves')
    check(names(img2) == ['(libre)'] + names(base)[2:], 'names after merge')
    check(it2[2].offset == items0[3].offset, 'last game did not move')

    # 3. remove the last game when only a gap is before it: the list ends at the loader
    p3 = gaps.plan_remove(reader(img2), it2, 2, PW)
    img3 = gaps.apply_to_image(img2, p3)
    it3 = items_from_image(img3)
    check([x.title for x in it3] == ['EZLoader'] and it3[0].last, 'trailing gap dropped, loader is last')
    check(names(img3) == [], 'no names left')

    # 4. add a small game into the big gap of step 1: remainder stays a gap
    small = addgame.prepare(bytes(base[items0[3].offset:items0[3].offset + items0[3].size]), 'Prueba')
    pa = gaps.plan_add(reader(img1), it1, small, PW)
    check(pa is not None and pa.offset == ff6.offset, 'small game placed in the gap')
    img4 = gaps.apply_to_image(img1, pa)
    it4 = items_from_image(img4)
    check([x.title for x in it4] == ['EZLoader', small.title, '(LIBRE)'] + t0[2:], 'game + remainder gap')
    check(it4[2].size == ff6.size - len(small.image), 'remainder size')
    check(units(img4, it4[1]) == small.image[0xBA] and units(img4, it4[2]) == units(base, ff6) - small.image[0xBA],
          'save space split between game and remainder')
    check(it4[3].offset == pkm.offset, 'games after the gap did not move')
    check(names(img4) == ['Prueba', '(libre)'] + names(base)[1:], 'names: game then gap')
    check(img4[PW:PW + 16] == b'\0' * 16, 'passwords cleared for game and gap')

    # 5. a game exactly the size of the gap: no remainder, it gets the whole save space, its save is cleared
    same = addgame.prepare(bytes(base[ff6.offset:ff6.offset + ff6.size]), 'FF6 otra vez')
    pf = gaps.plan_add(reader(img1), it1, same, PW)
    img5 = gaps.apply_to_image(img1, pf)
    it5 = items_from_image(img5)
    check([x.title for x in it5] == t0, 'exact fit: same list as before')
    check(pf.gap_left == 0 and units(img5, it5[1]) == units(base, ff6), 'exact fit keeps all the save space')
    check(pf.sram_clear == (0, units(base, ff6) * 0x1000), 'its save area is cleared')
    check(img5[ff6.offset:ff6.offset + ff6.size][0xC0:] == base[ff6.offset:ff6.offset + ff6.size][0xC0:],
          'game bytes written as given')

    # 6. no gap big enough: None (the app appends at the end)
    check(gaps.plan_add(reader(base), items0, small, PW) is None, 'no gaps: None')

    # 7. compaction: remove.compose on every gap, last first, closes them
    img7, it7 = img4, it4
    sram = bytes(range(256)) * 1024
    for k in [k for k, _ in gaps.gaps(it7)][::-1]:
        r = remove.compose(img7, it7, k, PW, sram)
        img7 = r.image + img7[len(r.image):]
        sram = r.sram if r.sram is not None else sram
        it7 = items_from_image(img7)
    check([x.title for x in it7] == ['EZLoader', small.title] + t0[2:], 'compacted: no gaps left')
    check(all(it7[k].offset == it7[k - 1].offset + it7[k - 1].size for k in range(1, len(it7))), 'contiguous')
    moved = bytearray(img7[it7[2].offset:it7[2].offset + it7[2].size])
    orig = bytearray(base[pkm.offset:pkm.offset + pkm.size])
    sites = savepatch.base_sites(orig)          # FLASH1M save position in the code moves with the save
    check(all(moved[s] == units(img7, it7[1]) for s in sites), f'save position in the moved game updated ({len(sites)})')
    for s in sites:
        moved[s] = orig[s] = 0
    check(moved == orig, 'moved game intact')
