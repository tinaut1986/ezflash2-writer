"""Free gaps in the EZLoader list: remove a game without moving the ones after it, reuse the space later.

The stock EZLoader turns every item of its list into a menu entry (it has no "hidden" flag), so a gap is
an item of its own: a valid GBA header with game code FREE, menu name "(libre)", the size of the space
(32 KiB units at 0xB8) and the save space it keeps (4 KiB units at 0xBA, so later saves stay where they
are). Its first bytes are a tiny program that goes back to the EZLoader menu, in case it is chosen there.

  - remove(i): item i becomes a gap (merged with gaps next to it); a gap left at the end of the list is
    dropped instead, as removing the last game always did.
  - add(game): the game goes into the gap where it fits best (ROM and save); what is left stays a gap.
    The gap's save space is cleared, so the game does not inherit an old save.
  - Compaction (closing every gap by moving the games after it) is remove.compose applied to each gap.

Plans are lists of byte patches; apply() rewrites only the 128 KiB erase blocks they touch, the EZLoader
block (0) last, each one read twice first and verified after.
"""
import pathlib
from dataclasses import dataclass, field

from .addgame import NAME_TABLE, NAME_TABLE_END, AddGameError
from .cart import BLOCK
from .flash import ERASE, rewrite_block
from .i18n import tr

GAP_CODE = 'FREE'
GAP_TITLE = b'(LIBRE)'
GAP_NAME = '(libre)'
SAVE_UNIT = 0x1000

# ARM code at 0xC0 (loader/gap_stub.s, built by tools/build_gap_stub.py): if the gap is chosen in the
# menu, it puts the cart's ROM and SRAM windows back to 0 and soft-resets, so the EZLoader comes back.
_STUB = (pathlib.Path(__file__).resolve().parent / 'gap_stub.bin').read_bytes()
_BRANCH_TO_C0 = 0xEA00002E                       # b 0xC0
HEADER_BYTES = 0x200                             # header + stub, written at the start of a gap


def is_gap(item):
    return item.code == GAP_CODE


def gap_header(logo, size, save_units, last=False):
    """First HEADER_BYTES bytes of a gap item. logo = the 156 bytes at 0x04 of any valid header."""
    h = bytearray(b'\xff' * HEADER_BYTES)
    h[:0xC0] = b'\0' * 0xC0
    h[0:4] = _BRANCH_TO_C0.to_bytes(4, 'little')
    h[4:0xA0] = logo
    h[0xA0:0xAC] = GAP_TITLE.ljust(12, b'\0')
    h[0xAC:0xB0] = GAP_CODE.encode('ascii')
    h[0xB0:0xB2] = b'00'
    h[0xB2] = 0x96
    h[0xB5] = 0xC0
    h[0xB8:0xBA] = (size // BLOCK).to_bytes(2, 'little')
    h[0xBA:0xBC] = save_units.to_bytes(2, 'little')
    h[0xBD] = (-sum(h[0xA0:0xBD]) - 0x19) & 0xFF
    h[0xBE] = 0xCF if last else 0xCE
    h[0xC0:0xC0 + len(_STUB)] = _STUB
    return bytes(h)


@dataclass
class Plan:
    patches: dict = field(default_factory=dict)     # absolute offset -> new bytes
    sram_clear: tuple = None                         # (offset, length) to fill with FF, or None
    offset: int = None                               # where the game goes (add)
    gap_left: int = 0                                # size of the gap left after the game (add)

    def blocks(self):
        out = set()
        for off, data in self.patches.items():
            out.update(range(off // ERASE, (off + len(data) - 1) // ERASE + 1))
        return sorted(out)


def _save_units(read, item):
    return read(item.offset + 0xBA, 1)[0]            # low byte, as the EZLoader uses it


def _records(table):
    recs, pos = [], 0
    while pos + 2 <= len(table) and table[pos] == 0x18:
        recs.append(table[pos:pos + 2 + table[pos + 1]])
        pos += 2 + table[pos + 1]
    return recs


def _record(name):
    return bytes([0x18, len(name)]) + name.encode('ascii')


def _tables(read, items, pw_off):
    recs = _records(read(NAME_TABLE, NAME_TABLE_END - NAME_TABLE))
    n = len(items) - 1
    if len(recs) != n:
        raise AddGameError(tr('La tabla de nombres tiene {n} nombres y la lista {m} juegos.', n=len(recs), m=n))
    if pw_off is None:                               # own loader: no password table
        return recs, [b'\0' * 8] * n
    pw = read(pw_off, 8 * n) if n else b''
    return recs, [pw[8 * k:8 * k + 8] for k in range(n)]


def _put_tables(plan, recs, entries, old_count, pw_off):
    table = b''.join(recs)
    if len(table) > NAME_TABLE_END - NAME_TABLE:
        raise AddGameError(tr('No hay sitio libre en la tabla de nombres del EZLoader.'))
    plan.patches[NAME_TABLE] = table.ljust(NAME_TABLE_END - NAME_TABLE, b'\xff')
    if pw_off is None:
        return
    slots = max(old_count, len(entries))
    plan.patches[pw_off] = b''.join(entries).ljust(8 * slots, b'\xff')


def logo_of(read):
    return read(4, 0x9C)                             # the EZLoader's own header is valid


def plan_remove(read, items, i, pw_off):
    """Turn game i into a gap (merging neighbouring gaps), or drop it if nothing but gaps follows."""
    if not 1 <= i < len(items):
        raise AddGameError(tr('Solo se pueden quitar juegos (el elemento 0 es el EZLoader).'))
    if is_gap(items[i]):
        raise AddGameError(tr('Eso ya es un hueco libre.'))
    recs, entries = _tables(read, items, pw_off)
    lo = i - 1 if i >= 2 and is_gap(items[i - 1]) else i
    hi = i + 1 if i + 1 < len(items) and is_gap(items[i + 1]) else i
    p = Plan()
    if hi == len(items) - 1:
        # nothing but free space after it: the list simply ends before the gap
        p.patches[items[lo - 1].offset + 0xBE] = b'\xcf'
        keep = range(lo - 1)                         # game numbers kept (loader not counted)
        new_recs = [recs[k] for k in keep]
        new_entries = [entries[k] for k in keep]
    else:
        size = items[hi].offset + items[hi].size - items[lo].offset
        units = sum(_save_units(read, items[k]) for k in range(lo, hi + 1))
        p.patches[items[lo].offset] = gap_header(logo_of(read), size, units)
        g0, g1 = lo - 1, hi - 1
        new_recs = recs[:g0] + [_record(GAP_NAME)] + recs[g1 + 1:]
        new_entries = entries[:g0] + [b'\0' * 8] + entries[g1 + 1:]
    _put_tables(p, new_recs, new_entries, len(entries), pw_off)
    return p


def gaps(items):
    return [(k, it) for k, it in enumerate(items) if k >= 1 and is_gap(it)]


def plan_add(read, items, game, pw_off):
    """Put a prepared game into the best-fitting gap. Returns None when no gap is big enough."""
    size = len(game.image)
    need_units = game.image[0xBA]
    fits = [(it.size, k, it) for k, it in gaps(items)
            if it.size >= size and _save_units(read, it) >= need_units]
    if not fits:
        return None
    _, k, gap = min(fits)
    return plan_into(read, items, k, game, pw_off)


def plan_into(read, items, k, game, pw_off, keep_save=False):
    """Put a prepared game in the place of item k (a gap, or a game being replaced): the game at the start
    of it, a gap with what is left of the space and of its save units. The saves of later games stay where
    they are. Item k's save area is cleared for the new game, unless keep_save. If item k is the last one,
    nothing is left after the game: it becomes the last item."""
    gap = items[k]
    size, need_units = len(game.image), game.image[0xBA]
    units = _save_units(read, gap)
    if size > gap.size or need_units > units:
        raise AddGameError(tr('«{name}» no cabe en ese sitio.', name=game.name))
    last = k == len(items) - 1
    recs, entries = _tables(read, items, pw_off)
    left = 0 if last else gap.size - size
    from .addgame import placed_image                 # FLASH1M: its save position goes into its code
    img = bytearray(placed_image(game, sum(_save_units(read, x) for x in items[1:k])))
    img[0xBA:0xBC] = (need_units if left or last else units).to_bytes(2, 'little')   # a full fit keeps all
    img[0xBD] = (-sum(img[0xA0:0xBD]) - 0x19) & 0xFF
    img[0xBE] = 0xCF if last else 0xCE                # a gap is never the last item
    p = Plan(offset=gap.offset, gap_left=left)
    p.patches[gap.offset] = bytes(img)
    g = k - 1
    new_recs = recs[:g] + [_record(game.name)] + recs[g + 1:]
    new_entries = entries[:g] + [b'\0' * 8] + entries[g + 1:]
    if left:
        p.patches[gap.offset + size] = gap_header(logo_of(read), left, units - need_units)
        new_recs.insert(g + 1, _record(GAP_NAME))
        new_entries.insert(g + 1, b'\0' * 8)
    _put_tables(p, new_recs, new_entries, len(entries), pw_off)
    save_off = sum(_save_units(read, x) for x in items[1:k]) * SAVE_UNIT
    keep_units = need_units if left or last else units
    if keep_units and not keep_save:
        p.sram_clear = (save_off, keep_units * SAVE_UNIT)
    return p


def apply_to_image(image, plan):
    """The plan applied to an image in memory (for tests and for checking a plan before writing)."""
    img = bytearray(image)
    for off, data in plan.patches.items():
        img[off:off + len(data)] = data
    return bytes(img)


def apply(cart, plan, progress=None):
    """Write the plan: SRAM first, then the blocks from the end of the cart, the EZLoader block last.
    Each block is read twice before it is changed and verified after (rewrite_block)."""
    if plan.sram_clear:
        off, n = plan.sram_clear
        if progress:
            progress(0, 1, tr('Vaciando la partida del hueco'))
        cart.write_sram(off, b'\xff' * n)
    order = sorted(plan.blocks(), key=lambda b: (b == 0, -b))
    for n, b in enumerate(order):
        old = cart.read(b * ERASE, ERASE)
        if old != cart.read(b * ERASE, ERASE):
            raise AddGameError(tr('El bloque {block} no se lee igual dos veces; no se hace nada.', block=f'0x{b:X}'))
        new = bytearray(old)
        base = b * ERASE
        for off, data in plan.patches.items():
            a, z = max(off, base), min(off + len(data), base + ERASE)
            if a < z:
                new[a - base:z - base] = data[a - off:z - off]
        rewrite_block(cart, b, bytes(new), expect_old=old)
        if progress:
            progress(n + 1, len(order), tr('Regrabando bloques'))
    return order
