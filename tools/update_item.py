"""Replace the data of one list item in place with a new .gba of the same padded size.
Keeps the list fields (size, save, last/next flag) of the item; rewrites the erase blocks it touches.
Usage: update_item.py <item index> new.gba [--dry-run]
"""
import pathlib
import sys
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from ezflash2.cart import EZCart  # noqa: E402
from ezflash2 import addgame, contacts  # noqa: E402
from ezflash2.flash import ERASE, rewrite_block  # noqa: E402

idx = int(sys.argv[1])
game = addgame.prepare(pathlib.Path(sys.argv[2]).read_bytes(), '')
with EZCart() as c:
    res = contacts.test(cart=c)
    if not res['ok']:
        sys.exit(contacts.describe(res))
    items = c.items()
    it = items[idx]
    if idx == 0 or len(game.image) != it.size:
        sys.exit(f'item {idx} ({it.title}) is {it.size} bytes, new image {len(game.image)}: not supported')
    img = bytearray(game.image)
    old_hdr = c.read(it.offset, 256)
    img[0xB4:0xC0] = old_hdr[0xB4:0xC0]                       # keep list fields as on the cart
    img[0xBD] = (-sum(img[0xA0:0xBD]) - 0x19) & 0xFF
    if img[0xBD] != old_hdr[0xBD]:
        sys.exit('header checksum would change; not supported here')
    first, last = it.offset // ERASE, (it.offset + it.size - 1) // ERASE
    print(f'item {idx} {it.title} at 0x{it.offset:07X}, {it.size} bytes; blocks {first:#x}-{last:#x}')
    plans = []
    for b in range(first, last + 1):
        old = c.read(b * ERASE, ERASE)
        new = bytearray(old)
        lo, hi = max(it.offset, b * ERASE), min(it.offset + it.size, (b + 1) * ERASE)
        new[lo - b * ERASE:hi - b * ERASE] = img[lo - it.offset:hi - it.offset]
        plans.append((b, old, bytes(new)))
        print(f'  block {b:#x}: {sum(1 for i in range(ERASE) if old[i] != new[i])} bytes change')
    if '--dry-run' in sys.argv:
        sys.exit(0)
    for b, old, new in plans:
        print(f'  block {b:#x}:', 'rewritten and verified' if rewrite_block(c, b, new, expect_old=old) else 'unchanged')
