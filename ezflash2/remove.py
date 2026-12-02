"""Remove any game from the EZLoader list.

The list is contiguous (each item starts where the previous one ends) and so are the saves in SRAM
(each game's save starts after the saves of the games before it). Removing item i therefore means:
  - moving every later item down by its size (flash, whole erase blocks rewritten),
  - moving the saves of later games down by its save size (SRAM),
  - removing its menu name and its password entry and closing the gaps (EZLoader block 0),
  - if it was the last item, marking the previous one as last.
`compose` builds the result in memory (pure, testable); `apply` writes only the erase blocks that change.
"""
from dataclasses import dataclass

from .addgame import NAME_TABLE, NAME_TABLE_END, AddGameError
from .cart import walk
from .flash import ERASE, rewrite_block
from .i18n import tr
from .savepatch import move_save

SAVE_UNIT = 0x1000


@dataclass
class RemoveResult:
    image: bytes          # new contents of [0, region_end)
    region_end: int       # end of the area that may change (old end of the list, erase-block aligned)
    sram: bytes           # new SRAM (or None if unchanged)
    removed: object


def _records(table):
    recs, pos = [], 0
    while pos + 2 <= len(table) and table[pos] == 0x18:
        recs.append(table[pos:pos + 2 + table[pos + 1]])
        pos += 2 + table[pos + 1]
    return recs


def compose(image, items, i, pw_off, sram=None):
    """image must cover [0, end of the last item rounded up to an erase block)."""
    if not 1 <= i < len(items):
        raise AddGameError(tr('Solo se pueden quitar juegos (el elemento 0 es el EZLoader).'))
    it = items[i]
    old_end = items[-1].offset + items[-1].size
    region_end = (old_end + ERASE - 1) // ERASE * ERASE
    if len(image) < region_end:
        raise ValueError('image too short')
    img = bytearray(image[:region_end])
    g = i - 1                                            # game number (loader not counted)

    # flash: close the gap
    tail = bytes(img[it.offset + it.size:old_end])
    img[it.offset:it.offset + len(tail)] = tail
    img[it.offset + len(tail):old_end] = b'\xff' * it.size
    if i == len(items) - 1:                              # removed the last item: previous becomes last
        img[items[i - 1].offset + 0xBE] = 0xCF

    # names
    table = bytes(img[NAME_TABLE:NAME_TABLE_END])
    recs = _records(table)
    if len(recs) != len(items) - 1:
        raise AddGameError(tr('La tabla de nombres tiene {n} nombres y la lista {m} juegos.', n=len(recs),
                              m=len(items) - 1))
    new_table = b''.join(r for k, r in enumerate(recs) if k != g)
    img[NAME_TABLE:NAME_TABLE_END] = new_table.ljust(NAME_TABLE_END - NAME_TABLE, b'\xff')

    # passwords: 8 bytes per game (the own loader has none: pw_off is None)
    n = len(items) - 1
    if pw_off is not None:
        entries = [bytes(img[pw_off + k * 8:pw_off + k * 8 + 8]) for k in range(n)]
        new_entries = b''.join(e for k, e in enumerate(entries) if k != g) + b'\xff' * 8
        img[pw_off:pw_off + n * 8] = new_entries

    # saves
    new_sram = None
    units = _save_units(image, it)
    if units:
        # later games' saves move down by `units`: FLASH1M games patched with their save position in the
        # code (savepatch.py) must get the new position too
        old_base = sum(_save_units(image, x) for x in items[1:i + 1])     # save offset of item i+1, now
        for x in items[i + 1:]:
            move_save(img, x.offset - it.size, x.size, old_base, old_base - units)
            old_base += _save_units(image, x)
    if sram is not None and units:
        save_off = sum(_save_units(image, x) for x in items[1:i]) * SAVE_UNIT
        used = sum(_save_units(image, x) for x in items[1:]) * SAVE_UNIT
        size = units * SAVE_UNIT
        s = bytearray(sram)
        s[save_off:used - size] = sram[save_off + size:used]
        s[used - size:used] = b'\xff' * size
        new_sram = bytes(s)

    # sanity: the new list walks to the expected items
    new_items = walk(lambda off: bytes(img[off:off + 256]) if off + 256 <= len(img) else bytes(256))
    want = [(x.title, x.size) for k, x in enumerate(items) if k != i]
    if [(x.title, x.size) for x in new_items] != want:
        raise AddGameError(tr('La lista resultante no es la esperada; no se hace nada.'))
    return RemoveResult(bytes(img), region_end, new_sram, it)


def _save_units(image, item):
    return image[item.offset + 0xBA]          # low byte, as the EZLoader uses it


def save_units_of(image, item):
    return _save_units(image, item)


def changed_blocks(old, new):
    return [b for b in range(0, len(new) // ERASE) if old[b * ERASE:(b + 1) * ERASE] != new[b * ERASE:(b + 1) * ERASE]]


def apply(cart, old_image, res, progress=None):
    """Write SRAM first (if it changes), then every erase block that differs. Each step is verified."""
    if res.sram is not None:
        if progress:
            progress(0, 1, tr('Moviendo partidas (SRAM)'))
        cart.write_sram(0, res.sram)
    blocks = changed_blocks(old_image, res.image)
    # rewrite from the end of the cart towards the start, the EZLoader block (0) last
    order = sorted(blocks, key=lambda b: (b == 0, -b))
    for n, b in enumerate(order):
        rewrite_block(cart, b, res.image[b * ERASE:(b + 1) * ERASE], expect_old=old_image[b * ERASE:(b + 1) * ERASE])
        if progress:
            progress(n + 1, len(order), tr('Regrabando bloques'))
    return blocks
