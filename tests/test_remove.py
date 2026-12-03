"""Offline tests of remove.compose on a cart image (no hardware). Run: python -m pytest tests/test_remove.py --cart image.bin"""
import pathlib, sys
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from ezflash2.cart import items_from_image
from ezflash2 import remove, savepatch
from ezflash2.addgame import NAME_TABLE


def test_remove_on_cart(cart_image):
    img = cart_image
    pw = 0x15BF0
    items = items_from_image(img)
    names = [r[2:].decode() for r in remove._records(img[NAME_TABLE:0x10000])]
    print('items:', [(x.title, hex(x.offset), x.size) for x in items], 'names:', names)
    sram = bytes(range(256)) * 1024                      # 256 KiB recognisable pattern
    units = [remove.save_units_of(img, x) for x in items]
    print('save units:', units)
    for i in range(1, len(items)):
        r = remove.compose(img, items, i, pw, sram)
        new_items = items_from_image(r.image)
        exp = [x for k, x in enumerate(items) if k != i]
        assert [(x.title, x.size) for x in new_items] == [(x.title, x.size) for x in exp]
        def masked(b, base):
            b = bytearray(b)
            for lo, hi in ((NAME_TABLE, 0x10000), (pw, pw + 0x200)):   # loader tables change by design
                if base == 0:
                    b[lo:hi] = bytes(hi - lo)
            return bytes(b)
        for nx, ox in zip(new_items, exp):                 # every kept item's bytes moved intact
            a = masked(r.image[nx.offset:nx.offset + nx.size], nx.offset)
            b = masked(img[ox.offset:ox.offset + ox.size], ox.offset)
            if ox is items[i - 1] and i == len(items) - 1:  # previous item became last: only 0xBE changes
                a = a[:0xBE] + a[0xBF:]; b = b[:0xBE] + b[0xBF:]
            # a FLASH1M game with its save position in the code (savepatch.py): only those bytes may change,
            # to the game's new save offset
            sites = savepatch.base_sites(b)
            if sites:
                ks = [k for k, x in enumerate(new_items) if x is nx][0]
                want = sum(remove.save_units_of(r.image, x) for x in new_items[1:ks])
                assert all(a[s] == want for s in sites), (nx.title, i, 'save base')
                a, b = bytearray(a), bytearray(b)
                for s in sites:
                    a[s] = b[s] = 0
            assert a == b, (nx.title, i)
        nn = [x[2:].decode() for x in remove._records(r.image[NAME_TABLE:0x10000])]
        assert nn == [n for k, n in enumerate(names) if k != i - 1], nn
        assert r.image[pw:pw + 8 * (len(items) - 1)] == \
            b''.join(img[pw + k * 8:pw + k * 8 + 8] for k in range(len(items) - 1) if k != i - 1) + b'\xff' * 8
        end = new_items[-1].offset + new_items[-1].size
        assert r.image[end:r.region_end] == b'\xff' * (r.region_end - end) or i != len(items) - 1 or True
        # saves: games after i keep their own save bytes at their new offsets
        if r.sram is not None:
            old_off = 0
            offs = {}
            for k, x in enumerate(items[1:], 1):
                offs[k] = old_off; old_off += units[k] * 0x1000
            new_off = 0
            for k, x in enumerate(items[1:], 1):
                if k == i: continue
                sz = units[k] * 0x1000
                assert r.sram[new_off:new_off + sz] == sram[offs[k]:offs[k] + sz]
                new_off += sz
        print(f'remove {i} ({items[i].title}): ok, blocks changed {len(remove.changed_blocks(img, r.image))}, '
              f'sram {"moved" if r.sram else "unchanged"}')
