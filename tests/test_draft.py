"""Pending changes (draft.py) written in one go (save.py), on made-up carts with both loaders.

Each edit is checked against the code that wrote it straight away before (gaps.py, remove.compose,
reorder.py, addgame.append), which the other tests cover: made through the draft and saved, the cart must come
out byte for byte the same. Then several edits at once, undo, and the cases that must be refused."""
import pytest

from cartsim import FakeCart, blank_cart, rom
from ezflash2 import addgame, draft, edit, gaps, own_loader, remove, reorder, save
from ezflash2.addgame import AddGameError
from ezflash2.cart import items_from_image
from ezflash2.flash import ERASE
from test_cart_edits import GAMES, body, names, prepared, with_saves

LOADERS = ['ezloader', 'own']


def make(loader, sizes=None):
    c = FakeCart(blank_cart(loader), sram=bytes(range(256)) * 1024)
    if sizes is None:
        for k in range(len(GAMES)):
            addgame.append(c, prepared(k), c.items())
    else:
        for k, size in enumerate(sizes):
            addgame.append(c, addgame.prepare(rom(f'G{k}', f'G{k}GE', size * 1024, 'SRAM'), f'Juego {k}'),
                           c.items())
    return with_saves(c)


@pytest.fixture(params=LOADERS)
def loader(request):
    return request.param


def twin(c):
    return FakeCart(bytes(c.image), bytes(c.sram))


def start(c):
    return draft.Draft(c.items(), c.menu_names(len(c.items()) - 1))


def write(c, d, install=False):
    p = save.plan(c, d, install_loader=install)
    save.write(c, p)
    return p


def pw(c):
    return addgame.password_table(c)


def same(a, b):
    assert a.items() == b.items()
    assert names(a.image) == names(b.image)
    assert bytes(a.image) == bytes(b.image)
    assert bytes(a.sram) == bytes(b.sram)


# --- nothing to do ------------------------------------------------------------------------------------------

def test_an_unchanged_draft_writes_nothing(loader, nor_flash):
    c = make(loader)
    p = save.plan(c, start(c))
    assert p.blocks == {} and p.new_sram is None


# --- each edit, against the code that did it before ----------------------------------------------------------

@pytest.mark.parametrize('i', [1, 2, 3])
def test_remove_is_the_same_as_before(loader, nor_flash, i):
    c = make(loader)
    ref = twin(c)
    gaps.apply(ref, gaps.plan_remove(ref.read, ref.items(), i, pw(ref)))
    d = start(c)
    d.remove(i - 1)
    write(c, d)
    same(c, ref)


def test_add_into_a_gap_and_at_the_end_is_the_same_as_before(loader, nor_flash):
    c = make(loader)
    gaps.apply(c, gaps.plan_remove(c.read, c.items(), 2, pw(c)))       # BRAVO's 224 KiB become a gap
    ref = twin(c)
    small = addgame.prepare(rom('DELTA', 'DDDE', 90 * 1024, 'SRAM'), 'Juego Delta')
    big = addgame.prepare(rom('ECHO', 'EEEE', 300 * 1024, 'SRAM'), 'Juego Echo')
    gaps.apply(ref, gaps.plan_add(ref.read, ref.items(), small, pw(ref)))
    assert gaps.plan_add(ref.read, ref.items(), big, pw(ref)) is None
    addgame.append(ref, big, ref.items())
    d = start(c)
    assert d.add(small) == 1 and d.add(big) == len(d.entries) - 1
    write(c, d)
    same(c, ref)


@pytest.mark.parametrize('i,step', [(1, +1), (2, +1), (3, -1), (2, -1)])
def test_move_is_the_same_as_before(loader, nor_flash, i, step):
    c = make(loader)
    ref = twin(c)
    items = ref.items()
    region = (items[-1].offset + items[-1].size + ERASE - 1) // ERASE * ERASE
    old = bytes(ref.image[:region])
    new, sram = reorder.compose_move(old, items, i, step, pw(ref), bytes(ref.sram))
    remove.apply(ref, old, remove.RemoveResult(new, region, sram, None))
    d = start(c)
    d.move(i - 1, i - 1 + step)
    write(c, d)
    same(c, ref)


def test_rename_and_replace_are_the_same_as_before(loader, nor_flash):
    c = make(loader)
    ref = twin(c)
    gaps.apply(ref, reorder.plan_rename(ref.read, ref.items(), 1, 'Alfa Renombrado', pw(ref)))
    g = addgame.prepare(rom('DELTA', 'DDDE', 90 * 1024, 'SRAM'), 'Juego Delta')
    gaps.apply(ref, reorder.plan_replace(ref.read, ref.items(), 2, g, pw(ref)))
    d = start(c)
    d.rename(0, 'Alfa Renombrado')
    d.replace(1, g)
    write(c, d)
    same(c, ref)


def test_compact_is_the_same_as_before(loader, nor_flash):
    c = make(loader, sizes=(100, 200, 150, 300, 120))
    for i in (4, 2):
        gaps.apply(c, gaps.plan_remove(c.read, c.items(), i, pw(c)))
    ref = twin(c)
    items = ref.items()
    region = (items[-1].offset + items[-1].size + ERASE - 1) // ERASE * ERASE
    image, sram = bytes(ref.image[:region]), bytes(ref.sram)
    new, new_sram, cur = image, sram, items
    for k in [k for k, it in enumerate(items) if k >= 1 and it.is_gap][::-1]:
        r = remove.compose(new, cur, k, pw(ref), new_sram)
        new, new_sram = r.image, (r.sram if r.sram is not None else new_sram)
        cur = items_from_image(new + b'\xff' * 256)
    remove.apply(ref, image, remove.RemoveResult(new, region, new_sram if new_sram != sram else None, None))
    d = start(c)
    d.compact()
    write(c, d)
    assert c.items() == ref.items() and names(c.image) == names(ref.image)
    # after the list and after the saves in use: leftovers (the old compaction cleared freed saves), not compared
    end = ref.items()[-1].offset + ref.items()[-1].size
    used = sum(it.save_units for it in ref.items()[1:]) * 0x1000
    assert bytes(c.image[:end]) == bytes(ref.image[:end]) and bytes(c.sram[:used]) == bytes(ref.sram[:used])


def test_installing_the_own_loader_with_the_save_is_the_same_as_before(nor_flash):
    c = make('ezloader')
    ref = twin(c)
    gaps.apply(ref, own_loader.plan_install(ref.read, ref.items()))
    gaps.apply(ref, gaps.plan_remove(ref.read, ref.items(), 1, None))
    d = start(c)
    d.remove(0)
    p = write(c, d, install=True)
    assert p.loader_original is not None and own_loader.is_own(c.items()[0])
    same(c, ref)


# --- several at once ------------------------------------------------------------------------------------------

def test_many_edits_in_one_save(loader, nor_flash, tmp_path):
    c = make(loader, sizes=(400, 300, 500, 200, 150))
    bodies = {it.title: body(c.image, it) for it in c.items()[1:]}
    sram0, items0 = bytes(c.sram), c.items()
    saves = {it.title: sram0[sum(x.save_units for x in items0[1:k]) * 0x1000:][:it.save_units * 0x1000]
             for k, it in enumerate(items0) if k >= 1}
    image0 = bytes(c.image)
    d = start(c)
    d.remove(1)                                                  # G1 -> gap
    d.move(4, 0)                                                 # G4 first
    d.rename(1, 'Cero')                                          # G0
    new = addgame.prepare(rom('NEW', 'NEWE', 250 * 1024, 'SRAM'), 'Nuevo')
    k = d.add(new)                                               # into G1's gap (300 KiB)
    d.set_save(k, b'\x5a' * 0x8000)
    p = save.plan(c, d)
    snap = edit.snapshot_of(p.old, tmp_path, 'antes de guardar', p.sram if p.new_sram is not None else None)
    save.write(c, p)
    got = c.items()
    assert [it.title for it in got[1:]] == ['G4', 'G0', 'NEW', '(LIBRE)', 'G2', 'G3']
    assert names(c.image) == ['Juego 4', 'Cero', 'Nuevo', '(libre)', 'Juego 2', 'Juego 3']
    sram, o = bytes(c.sram), 0
    for it in got[1:]:
        n = it.save_units * 0x1000
        if it.title in bodies:
            assert body(c.image, it) == bodies[it.title]
            assert sram[o:o + n] == saves[it.title]
        elif it.title == 'NEW':
            assert sram[o:o + n] == b'\x5a' * 0x8000
        o += n
    # nothing to do any more; and the snapshot puts everything back
    assert save.plan(c, start(c)).blocks == {}
    edit.restore_snapshot(c, snap)
    assert bytes(c.image) == image0 and bytes(c.sram) == sram0


def test_only_the_blocks_that_change_are_written(nor_flash):
    c = make('own', sizes=(400, 300, 500, 200, 150))
    d = start(c)
    d.rename(2, 'Otro nombre')
    c.erased.clear()
    write(c, d)
    assert c.erased == [0]


def test_undo(nor_flash):
    c = make('own')
    d = start(c)
    before = [(e.kind, e.size, e.name) for e in d.entries]
    d.remove(0)
    d.rename(1, 'X')
    assert d.pending() == 2 and d.undo().startswith('renombrar') and d.undo().startswith('quitar')
    assert [(e.kind, e.size, e.name) for e in d.entries] == before and d.undo() is None
    assert save.plan(c, d).blocks == {}


# --- refused ----------------------------------------------------------------------------------------------

def test_refused_edits_change_nothing(nor_flash):
    c = make('own')
    d = start(c)
    with pytest.raises(AddGameError):
        d.add(addgame.prepare(rom('HUGE', 'HHHE', 33 * 1024 * 1024, 'SRAM'), 'Enorme'))
    d.remove(1)
    with pytest.raises(AddGameError):
        d.move(1, 2)                                             # the gap would be last
    with pytest.raises(AddGameError):
        d.rename(1, 'Hueco')
    with pytest.raises(AddGameError):
        d.replace(0, addgame.prepare(rom('BIG', 'BIGE', 300 * 1024, 'SRAM'), 'Grande'))
    assert d.pending() == 1


def test_a_draft_for_another_cart_is_refused(nor_flash):
    c = make('own')
    d = start(c)
    gaps.apply(c, gaps.plan_remove(c.read, c.items(), 1, None))
    with pytest.raises(AddGameError):
        save.plan(c, d)


# --- the summary shown before saving -------------------------------------------------------------------------

def test_summary_is_the_result_not_the_steps(nor_flash):
    c = make('own', sizes=(400, 300, 500, 200, 150))
    d = start(c)
    d.rename(0, 'Primero')
    d.remove(0)                                                  # renamed, then removed: only "removed"
    g = addgame.prepare(rom('NEW', 'NEWE', 100 * 1024, 'SRAM'), 'Nuevo')
    k = d.add(g)
    d.remove(k)                                                  # added, then removed: nothing
    rep = addgame.prepare(rom('REP', 'REPE', 400 * 1024, 'SRAM'), 'Otro')
    d.replace(2, rep)
    d.rename(4, 'Tres')                                          # after REP's leftover gap
    d.move(5, 1)
    s = d.summary()
    assert s['added'] == [] and s['replaced'] == [('Juego 2', 'Otro')]
    assert s['removed'] == ['Juego 0'] and s['renamed'] == [('Juego 3', 'Tres')]
    assert [n for n, _ in s['moved']] == ['Juego 4', 'Juego 1', 'Tres']     # Tres is pushed back by Juego 4
    assert s['write'] == len(rep.image) + sum(size for _, size in s['moved'])
    assert s['saves'] == [] and s['gaps'] == c.items()[1].size + c.items()[3].size - len(rep.image)
