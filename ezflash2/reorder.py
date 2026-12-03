"""Change the list without adding or removing anything (issue #7): rename a game in the menu, move a game up
or down, replace a game by another one in its place.

  - rename: only the menu name changes (the name table in block 0).
  - move: the item swaps places with its neighbour. Their data, their saves in the SRAM, their menu names and
    their password entries swap; the FLASH1M games among them get their new save position in their code
    (savepatch.move_save); the item that ends up last gets the "last" mark. Nothing else on the cart moves,
    so only block 0 and the blocks under the two items are rewritten.
  - replace: gaps.plan_into, as when a game goes into a free gap; what is left of the space becomes a gap.

move works on an image in memory (compose_move: pure, testable) of which only block 0 and the two items need
to be real: reads_for_move says which parts to read.
"""
import re

from .addgame import AddGameError
from .cart import walk
from .flash import ERASE
from . import gaps
from .gaps import Plan, _put_tables, _record, _tables, is_gap
from .i18n import tr
from .savepatch import move_save

SAVE_UNIT = 0x1000
NAME_MAX = 30


def clean_name(name):
    """A menu name as the loaders show it: printable ASCII, at most 30 characters."""
    return re.sub(r'[^ -~]', '', name).strip()[:NAME_MAX]


# --- rename -----------------------------------------------------------------------------------------------

def plan_rename(read, items, i, name, pw_off):
    if not 1 <= i < len(items):
        raise AddGameError(tr('Solo se pueden renombrar juegos (el elemento 0 es el cargador).'))
    if is_gap(items[i]):
        raise AddGameError(tr('Un hueco libre no tiene nombre propio.'))
    name = clean_name(name)
    if not name:
        raise AddGameError(tr('El nombre está vacío (solo valen letras sin acentos, números y signos básicos).'))
    recs, entries = _tables(read, items, pw_off)
    recs[i - 1] = _record(name)
    p = Plan()
    _put_tables(p, recs, entries, len(entries), None)     # passwords do not change
    return p


# --- move -------------------------------------------------------------------------------------------------

def _units(image, item):
    return image[item.offset + 0xBA]          # low byte, as the loaders use it


def move_span(items, i, step):
    """The two items that swap (a, a+1) and the bytes they cover; checks the move is possible."""
    j = i + step
    if not 1 <= i < len(items) or not 1 <= j < len(items):
        raise AddGameError(tr('Ese juego no se puede mover más en esa dirección.'))
    a = min(i, j)
    if is_gap(items[a]) and a + 1 == len(items) - 1:
        raise AddGameError(tr('Un hueco libre no puede quedar al final de la lista.'))
    return a, items[a].offset, items[a + 1].offset + items[a + 1].size


def reads_for_move(items, i, step):
    """Erase blocks compose_move needs to see: block 0 (names, passwords) and the blocks under both items."""
    _, start, end = move_span(items, i, step)
    return sorted({0} | set(range(start // ERASE, (end + ERASE - 1) // ERASE)))


def image_for_move(read, items, i, step, progress=None):
    """The image compose_move needs, read from the cart: the blocks reads_for_move names (each read twice and
    compared) and the header of every item (so the result can be checked by walking the whole list); the
    rest is FF, the same before and after, so it is never written. Returns (image, blocks read)."""
    blocks = reads_for_move(items, i, step)
    image = bytearray(b'\xff' * ((max(blocks) + 1) * ERASE))
    for it in items:
        if it.offset + 256 <= len(image):
            h = read(it.offset, 256)
            if h != read(it.offset, 256):
                raise AddGameError(tr('La tarjeta no se ha leído igual dos veces; no se ha escrito nada.'))
            image[it.offset:it.offset + 256] = h
    for n, b in enumerate(blocks):
        data = read(b * ERASE, ERASE)
        if data != read(b * ERASE, ERASE):
            raise AddGameError(tr('La tarjeta no se ha leído igual dos veces; no se ha escrito nada.'))
        image[b * ERASE:(b + 1) * ERASE] = data
        if progress:
            progress(n + 1, len(blocks), tr('Leyendo'))
    return bytes(image), blocks


def compose_move(image, items, i, step, pw_off, sram=None):
    """Item i swaps places with item i+step (step -1: up, +1: down). image covers at least
    [0, end of the later item rounded up to an erase block). Returns (new image, new SRAM or None)."""
    a, start, end = move_span(items, i, step)
    x, y = items[a], items[a + 1]
    img = bytearray(image)
    if len(img) < (end + ERASE - 1) // ERASE * ERASE:
        raise ValueError('image too short')
    xd, yd = bytes(image[x.offset:x.offset + x.size]), bytes(image[y.offset:y.offset + y.size])
    img[start:start + y.size] = yd
    img[start + y.size:end] = xd
    if a + 1 == len(items) - 1:                         # the later one was the last item: now x is
        img[start + 0xBE] = 0xCE
        img[start + y.size + 0xBE] = 0xCF

    # saves: y's save now comes before x's
    base = sum(_units(image, it) for it in items[1:a])
    ux, uy = _units(image, x), _units(image, y)
    move_save(img, start, y.size, base + ux, base)
    move_save(img, start + y.size, x.size, base, base + uy)
    new_sram = None
    if sram is not None and ux and uy:      # with only one save among them, it stays where it is
        s = bytearray(sram)
        o = base * SAVE_UNIT
        sx, sy = sram[o:o + ux * SAVE_UNIT], sram[o + ux * SAVE_UNIT:o + (ux + uy) * SAVE_UNIT]
        s[o:o + len(sy) + len(sx)] = sy + sx
        new_sram = bytes(s) if s != sram else None

    # names and passwords
    read = lambda off, n: bytes(image[off:off + n])     # noqa: E731
    recs, entries = _tables(read, items, pw_off)
    g = a - 1
    recs[g], recs[g + 1] = recs[g + 1], recs[g]
    entries[g], entries[g + 1] = entries[g + 1], entries[g]
    p = Plan()
    _put_tables(p, recs, entries, len(entries), pw_off)
    for off, data in p.patches.items():
        img[off:off + len(data)] = data

    # sanity: the new list walks to the same items with these two swapped
    new_items = walk(lambda off: bytes(img[off:off + 256]) if off + 256 <= len(img) else bytes(256))
    want = [(it.title, it.size) for it in items]
    want[a], want[a + 1] = want[a + 1], want[a]
    if [(it.title, it.size) for it in new_items] != want:
        raise AddGameError(tr('La lista resultante no es la esperada; no se hace nada.'))
    return bytes(img), new_sram


# --- replace ----------------------------------------------------------------------------------------------

def plan_replace(read, items, i, game, pw_off, keep_save=False):
    """Game i is replaced by a prepared game of the same size or smaller, whose save fits in i's."""
    if not 1 <= i < len(items) or is_gap(items[i]):
        raise AddGameError(tr('Solo se puede sustituir un juego.'))
    it = items[i]
    if len(game.image) > it.size:
        raise AddGameError(tr('«{name}» ocupa {need} y el sitio de «{old}» es de {have}: tiene que ser igual o '
                              'más pequeño.', name=game.name, old=it.title, need=f'{len(game.image) // 1024} KB',
                              have=f'{it.size // 1024} KB'))
    have, need = read(it.offset + 0xBA, 1)[0], game.image[0xBA]
    if need > have and i != len(items) - 1:
        raise AddGameError(tr('La partida de «{name}» necesita {need} KB y la de «{old}» tiene {have} KB.',
                              name=game.name, old=it.title, need=need * 4, have=have * 4))
    if need > have:
        # the last game: its save can grow into the free SRAM after it, as an append would
        from .addgame import check_save_space
        check_save_space(sum(read(x.offset + 0xBA, 1)[0] for x in items[1:i]), need)
        return gaps.plan_into(_with_units(read, it.offset, need), items, i, game, pw_off, keep_save)
    return gaps.plan_into(read, items, i, game, pw_off, keep_save)


def _with_units(read, offset, units):
    """read, with the save units of the item at offset seen as `units`."""
    def r(off, n):
        data = bytearray(read(off, n))
        if off <= offset + 0xBA < off + n:
            data[offset + 0xBA - off] = units
        return bytes(data)
    return r
