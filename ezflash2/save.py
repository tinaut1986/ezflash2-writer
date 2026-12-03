"""Write a Draft (draft.py) to the cart: work out the new contents of every erase block that changes and of
the SRAM, keep a snapshot of what they hold now, then write the SRAM and the blocks, each one verified.

  plan(cart, draft, ...)   reads what it needs (each read twice and compared) and returns a Plan: the new
                           contents of the blocks that change, the old ones (for the snapshot), the SRAM
                           before and after. Nothing is written.
  write(cart, plan, ...)   SRAM first, then the blocks from the end of the cart towards the start, block 0
                           (the loader, the names, the passwords) last; then the list is read back and checked.

What changes, item by item (item k at the offset the entries before it add up to):
  - a game from the cart at the same place: only its "last" mark if that changed, and, for a FLASH1M game
    patched for this cart, the save position in its code if the saves before it changed (savepatch);
  - a game from the cart at another place: all of it, read from where it is now;
  - a new game: its image (placed_image: FLASH1M save position) with its save units and "last" mark;
  - a gap: a gap header (gaps.gap_header) unless the same gap is already there;
  - block 0: the name table and, with the EZLoader, the password table in the new order; or the own loader
    (own_loader.item_image) when it is to be installed.
The SRAM: every game's save goes where the new list puts it (from where it is now, empty, or an imported
file); what gaps and the space after the saves hold is left as it is.
"""
from dataclasses import dataclass

from . import own_loader
from .addgame import NAME_TABLE, NAME_TABLE_END, AddGameError, placed_image
from .cart import walk
from .flash import ERASE, cart_size, rewrite_block
from .gaps import _record, gap_header, logo_of
from .i18n import tr
from .savepatch import move_save

UNIT = 0x1000
FLASH1M_UNITS = 32          # 128 KiB


@dataclass
class Plan:
    blocks: dict            # block -> new 128 KiB
    old: dict               # block -> what it holds now
    sram: bytes             # the SRAM now
    new_sram: bytes         # the SRAM after, or None if it does not change
    items: list             # (offset, size, title) of the list after, for the check
    names: list             # menu names after
    loader_original: bytes  # the EZLoader item being replaced by the own loader (to keep a copy), or None


def _read2(read, off, n, what):
    a = read(off, n)
    if a != read(off, n):
        raise AddGameError(tr('{what} no se ha leído igual dos veces; no se ha escrito nada.', what=what))
    return a


def plan(cart, draft, install_loader=False, progress=None, cancelled=lambda: False):
    """The Plan for writing `draft`. The cart must still have the list the draft started from."""
    tell = progress or (lambda *_: None)
    items = cart.items()
    if [(i.offset, i.size, i.title, i.code) for i in items] != \
            [(i.offset, i.size, i.title, i.code) for i in draft.base]:
        raise AddGameError(tr('La lista de la tarjeta no es la que se leyó (¿otra tarjeta?). Vuelve a leerla; los '
                              'cambios pendientes se pierden.'))
    read = cart.read
    pw_off = None if install_loader else _password_table(cart)
    entries, offsets = draft.entries, draft.offsets()
    end = draft.end()
    base_end = draft.base[-1].offset + draft.base[-1].size
    if end > max(cart_size(cart), base_end):
        raise AddGameError(tr('Los juegos no caben en la tarjeta.'))
    if end > own_loader.SEES and (install_loader or own_loader.is_own(draft.loader)):
        raise AddGameError(tr('El cargador propio solo ve los primeros 32 MB de la tarjeta y la lista pasaría de '
                              'ahí: los juegos del final no saldrían en su menú. Para usar más espacio la tarjeta '
                              'necesita el EZLoader original. No se ha escrito nada.'))

    patches = {}            # offset -> bytes (whole items or small changes)

    # the loader: its "last" mark, or the own loader in its place (the name table is set below)
    original = None
    logo = logo_of(read)        # gap headers copy the loader's (valid) logo
    if install_loader:
        original = _read2(read, 0, draft.loader.size, tr('El cargador'))
        img = bytearray(own_loader.item_image(read, draft.loader))
        img[0xBE] = 0xCE if entries else 0xCF
        patches[0] = bytes(img[:NAME_TABLE])
        logo = bytes(img[4:0xA0])
        if len(img) > NAME_TABLE_END:
            patches[NAME_TABLE_END] = bytes(img[NAME_TABLE_END:])
    else:
        patches[0xBE] = bytes([0xCE if entries else 0xCF])

    # the items
    sram_now = cart.read_sram()
    if sram_now != cart.read_sram():
        raise AddGameError(tr('La SRAM no se ha leído igual dos veces; no se ha escrito nada.'))
    new_sram = bytearray(sram_now)
    units_before = 0
    total = sum(e.size for e in entries if e.kind != 'gap')
    done = 0
    for k, (e, off) in enumerate(zip(entries, offsets)):
        if cancelled():
            raise AddGameError(tr('Cancelado. No se ha escrito nada.'))
        last = k == len(entries) - 1
        flag = 0xCF if last else 0xCE
        base_now = e.src_save // UNIT if e.src_save is not None else None
        if e.kind == 'gap':
            same = e.src is not None and e.src.offset == off and e.src.size == e.size \
                and e.src.save_units == e.units
            if not same:
                patches[off] = gap_header(logo, e.size, e.units)
        elif e.kind == 'new':
            img = bytearray(placed_image(e.game, units_before))
            img[0xBA:0xBC] = e.units.to_bytes(2, 'little')
            img[0xBD] = (-sum(img[0xA0:0xBD]) - 0x19) & 0xFF
            img[0xBE] = flag
            patches[off] = bytes(img)
            done += e.size
        else:                                                   # a game from the cart
            moved = off != e.src.offset
            # only FLASH1M games (128 KiB of save) carry their save position in their code
            save_moved = e.units == FLASH1M_UNITS and base_now != units_before
            if moved or save_moved:
                data = bytearray(_read2(read, e.src.offset, e.size, f'«{e.name}»'))
                if save_moved:
                    move_save(data, 0, e.size, base_now, units_before)
                data[0xBE] = flag
                patches[off] = bytes(data)
            elif read(off + 0xBE, 1)[0] != flag:
                patches[off + 0xBE] = bytes([flag])
            done += e.size
        tell(done, total or 1, tr('Leyendo lo que se mueve'))
        # its save
        if e.kind != 'gap' and e.units:
            dst, n = units_before * UNIT, e.units * UNIT
            if isinstance(e.save, bytes):
                new_sram[dst:dst + n] = e.save[:n].ljust(n, b'\xff')
            elif e.save == 'empty' or (e.save == 'keep' and e.src_save is None):
                new_sram[dst:dst + n] = b'\xff' * n
            else:                                               # as it is, or a replaced game's save kept
                src = sram_now[e.src_save:e.src_save + n]
                new_sram[dst:dst + n] = src.ljust(n, b'\xff')
        units_before += e.units

    # block 0: names and passwords in the new order
    recs = [_record(e.name) for e in entries]
    table = b''.join(recs)
    if len(table) > NAME_TABLE_END - NAME_TABLE:
        raise AddGameError(tr('No hay sitio libre en la tabla de nombres del EZLoader.'))
    patches[NAME_TABLE] = table.ljust(NAME_TABLE_END - NAME_TABLE, b'\xff')
    if pw_off is not None:
        old_n = len(draft.base) - 1
        old = _read2(read, pw_off, 8 * old_n, tr('La tabla de contraseñas')) if old_n else b''
        new = b''.join(old[8 * (e.src_index - 1):8 * e.src_index] if e.kind == 'cart' else b'\0' * 8
                       for e in entries)
        patches[pw_off] = new.ljust(8 * max(old_n, len(entries)), b'\xff')

    # the blocks: what they hold now (read twice) and what they will hold
    touched = sorted({b for off, data in patches.items()
                      for b in range(off // ERASE, (off + len(data) - 1) // ERASE + 1)})
    old_blocks, new_blocks = {}, {}
    for n, b in enumerate(touched):
        if cancelled():
            raise AddGameError(tr('Cancelado. No se ha escrito nada.'))
        cur = _read2(read, b * ERASE, ERASE, tr('El bloque {block}', block=f'0x{b:X}'))
        new = bytearray(cur)
        base = b * ERASE
        for off, data in patches.items():
            a, z = max(off, base), min(off + len(data), base + ERASE)
            if a < z:
                new[a - base:z - base] = data[a - off:z - off]
        if bytes(new) != cur:
            old_blocks[b], new_blocks[b] = cur, bytes(new)
        tell(n + 1, len(touched), tr('Comparando bloques'))
    after = [(0, draft.loader.size, 'EZLOADER2' if install_loader else draft.loader.title)]
    after += [(off, e.size, e.game.title if e.kind == 'new' else e.title) for e, off in zip(entries, offsets)]
    return Plan(new_blocks, old_blocks, sram_now, bytes(new_sram) if new_sram != sram_now else None, after,
                [e.name for e in entries], original)


def _password_table(cart):
    from .addgame import password_table
    return password_table(cart)


def write(cart, p, progress=None):
    """Write the plan: SRAM, then blocks from the end towards the start, block 0 last; then check the list."""
    tell = progress or (lambda *_: None)
    if p.new_sram is not None:
        tell(0, 1, tr('Escribiendo las partidas (SRAM)'))
        cart.write_sram(0, p.new_sram, progress=progress)
    order = sorted(p.blocks, key=lambda b: (b == 0, -b))
    for n, b in enumerate(order):
        rewrite_block(cart, b, p.blocks[b], expect_old=p.old[b])
        tell(n + 1, len(order), tr('Grabando bloques'))
    got = walk(lambda off: cart.read(off, 256))
    if [(i.offset, i.size) for i in got] != [(o, s) for o, s, _ in p.items]:
        raise AddGameError(tr('La lista grabada no es la esperada. Usa «Restaurar instantánea…» con la instantánea '
                              'de este guardado.'))
    names = cart.menu_names(len(p.names)) if hasattr(cart, 'menu_names') else None
    if names is not None and names != p.names:
        raise AddGameError(tr('Los nombres grabados no son los esperados. Usa «Restaurar instantánea…» con la '
                              'instantánea de este guardado.'))
    return order
