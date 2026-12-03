"""Issue #7 on a made-up cart (cartsim.py), with the EZLoader stand-in and with the own loader: renaming a game,
moving a game up and down (data, saves, names and passwords follow it), replacing a game in its place."""
import pytest

from cartsim import FakeCart, blank_cart, rom
from ezflash2 import addgame, gaps, remove, reorder
from ezflash2.addgame import AddGameError
from ezflash2.flash import ERASE
from test_cart_edits import GAMES, body, names, prepared, with_saves

LOADERS = ['ezloader', 'own']


@pytest.fixture(params=LOADERS)
def cart(request, nor_flash):
    c = FakeCart(blank_cart(request.param), sram=bytes(range(256)) * 1024)
    for k in range(len(GAMES)):
        addgame.append(c, prepared(k), c.items())
    return with_saves(c)


def pw(c):
    return addgame.password_table(c)


def titles(c):
    return [it.title for it in c.items()]


def save_of(c, title):
    """The SRAM bytes of a game's save, found from the list as the loader finds it."""
    o = 0
    for it in c.items()[1:]:
        n = it.save_units * 0x1000
        if it.title == title:
            return bytes(c.sram[o:o + n])
        o += n


# --- rename -------------------------------------------------------------------------------------------------

def test_rename_changes_only_the_name(cart):
    before = bytes(cart.image)
    p = reorder.plan_rename(cart.read, cart.items(), 2, '  Bravo: Edición Especial ', pw(cart))
    assert p.blocks() == [0]
    gaps.apply(cart, p)
    assert names(cart.image) == ['Juego Alpha', 'Bravo: Edicin Especial', 'Juego Charlie']
    changed = [k for k in range(len(before)) if before[k] != cart.image[k]]
    assert all(addgame.NAME_TABLE <= k < addgame.NAME_TABLE_END for k in changed)


def test_rename_trims_long_names_and_refuses_empty_ones(cart):
    gaps.apply(cart, reorder.plan_rename(cart.read, cart.items(), 1, 'x' * 50, pw(cart)))
    assert names(cart.image)[0] == 'x' * 30
    with pytest.raises(AddGameError):
        reorder.plan_rename(cart.read, cart.items(), 1, 'ñññ', pw(cart))
    with pytest.raises(AddGameError):
        reorder.plan_rename(cart.read, cart.items(), 0, 'Loader', pw(cart))


def test_rename_refuses_a_gap(cart):
    gaps.apply(cart, gaps.plan_remove(cart.read, cart.items(), 2, pw(cart)))
    with pytest.raises(AddGameError):
        reorder.plan_rename(cart.read, cart.items(), 2, 'Hueco', pw(cart))


# --- move ---------------------------------------------------------------------------------------------------

def move(c, i, step, partial=False):
    """Move item i on the cart as the app does: compose in memory, write the blocks that change. With partial,
    only the blocks reads_for_move names are real in the image (the rest FF), as the app reads it."""
    items = c.items()
    end = items[-1].offset + items[-1].size
    region = (end + ERASE - 1) // ERASE * ERASE
    if partial:
        old, _ = reorder.image_for_move(c.read, items, i, step)
        region = len(old)
    else:
        old = bytes(c.image[:region])
    new, sram = reorder.compose_move(old, items, i, step, pw(c), bytes(c.sram))
    remove.apply(c, old, remove.RemoveResult(new, region, sram, None))


@pytest.mark.parametrize('partial', [False, True])
def test_moving_down_swaps_data_saves_and_names(cart, partial):
    items = cart.items()
    bodies = {it.title: body(cart.image, it) for it in items[1:]}
    saves = {it.title: save_of(cart, it.title) for it in items[1:]}
    move(cart, 1, +1, partial)
    assert titles(cart) == [titles(cart)[0], 'BRAVO', 'ALPHA', 'CHARLIE']
    assert names(cart.image) == ['Juego Bravo', 'Juego Alpha', 'Juego Charlie']
    for it in cart.items()[1:]:
        assert body(cart.image, it) == bodies[it.title]
        assert save_of(cart, it.title) == saves[it.title]
    assert [it.last for it in cart.items()] == [False, False, False, True]


def test_moving_reads_only_what_it_needs_on_a_fuller_cart(nor_flash):
    """With games before the two that swap lying outside the blocks read (as on a real cart), the move still
    works: the image the app builds holds their headers too (seen on hardware 2026-12-03: "the resulting
    list is not the expected one")."""
    c = FakeCart(blank_cart('own'), sram=bytes(range(256)) * 1024)
    for k, size in enumerate((400, 300, 500, 200, 150)):
        g = addgame.prepare(rom(f'G{k}', f'G{k}GE', size * 1024, 'SRAM'), f'Juego {k}')
        addgame.append(c, g, c.items())
    with_saves(c)
    items = c.items()
    assert reorder.reads_for_move(items, 5, -1)[1] * ERASE > items[2].offset + 0x100   # G0, G1 are not read
    bodies = {it.title: body(c.image, it) for it in items[1:]}
    saves = {it.title: save_of(c, it.title) for it in items[1:]}
    move(c, 5, -1, partial=True)
    assert [it.title for it in c.items()[1:]] == ['G0', 'G1', 'G2', 'G4', 'G3']
    for it in c.items()[1:]:
        assert body(c.image, it) == bodies[it.title] and save_of(c, it.title) == saves[it.title]


def test_moving_the_last_game_up_moves_the_last_mark(cart):
    move(cart, 3, -1)
    assert titles(cart)[1:] == ['ALPHA', 'CHARLIE', 'BRAVO']
    assert [it.last for it in cart.items()] == [False, False, False, True]
    assert names(cart.image) == ['Juego Alpha', 'Juego Charlie', 'Juego Bravo']


def test_moving_down_then_up_gives_back_the_same_cart(cart):
    before, sram = bytes(cart.image), bytes(cart.sram)
    move(cart, 2, +1)
    move(cart, 3, -1)
    assert bytes(cart.image) == before and bytes(cart.sram) == sram


def test_cannot_move_past_the_ends_or_leave_a_gap_last(cart):
    items = cart.items()
    with pytest.raises(AddGameError):
        reorder.move_span(items, 1, -1)              # item 0 is the loader
    with pytest.raises(AddGameError):
        reorder.move_span(items, 3, +1)
    gaps.apply(cart, gaps.plan_remove(cart.read, cart.items(), 2, pw(cart)))
    with pytest.raises(AddGameError):
        reorder.move_span(cart.items(), 2, +1)       # the gap would end the list


# --- replace ------------------------------------------------------------------------------------------------

def test_replace_with_a_smaller_game_leaves_a_gap(cart):
    after = save_of(cart, 'CHARLIE')
    g = addgame.prepare(rom('DELTA', 'DDDE', 90 * 1024, 'SRAM'), 'Juego Delta')    # 96 KiB < BRAVO's 224
    gaps.apply(cart, reorder.plan_replace(cart.read, cart.items(), 2, g, pw(cart)))
    items = cart.items()
    assert titles(cart)[1:] == ['ALPHA', 'DELTA', '(LIBRE)', 'CHARLIE']
    assert names(cart.image) == ['Juego Alpha', 'Juego Delta', '(libre)', 'Juego Charlie']
    assert items[2].size + items[3].size == 224 * 1024
    assert save_of(cart, 'DELTA') == b'\xff' * 0x8000         # a fresh save, not BRAVO's
    assert save_of(cart, 'CHARLIE') == after


def test_replace_can_keep_the_save(cart):
    old = save_of(cart, 'BRAVO')
    g = addgame.prepare(rom('BRAVO', 'BBBE', 200 * 1024, 'SRAM', seed='v2'), 'Juego Bravo v2')
    gaps.apply(cart, reorder.plan_replace(cart.read, cart.items(), 2, g, pw(cart), keep_save=True))
    assert titles(cart)[1:] == ['ALPHA', 'BRAVO', 'CHARLIE'] and save_of(cart, 'BRAVO') == old
    assert names(cart.image)[1] == 'Juego Bravo v2'


def test_replace_the_last_game(cart):
    g = addgame.prepare(rom('ECHO', 'EEEE', 20 * 1024, 'SRAM'), 'Juego Echo')   # CHARLIE has no save
    gaps.apply(cart, reorder.plan_replace(cart.read, cart.items(), 3, g, pw(cart)))
    assert titles(cart)[1:] == ['ALPHA', 'BRAVO', 'ECHO'] and cart.items()[-1].last
    assert save_of(cart, 'ECHO') == b'\xff' * 0x8000


def test_replace_refuses_a_bigger_game_or_save(cart):
    big = addgame.prepare(rom('FOXTROT', 'FFFE', 300 * 1024, 'SRAM'), 'Juego Foxtrot')
    with pytest.raises(AddGameError):
        reorder.plan_replace(cart.read, cart.items(), 2, big, pw(cart))
    small_with_save = addgame.prepare(rom('GOLF', 'GGGE', 20 * 1024, 'SRAM'), 'Juego Golf')
    gaps.apply(cart, gaps.plan_remove(cart.read, cart.items(), 3, pw(cart)))   # CHARLIE gone: list ends at BRAVO
    g0 = addgame.prepare(rom('HOTEL', 'HHHE', 20 * 1024), 'Juego Hotel')        # no save
    gaps.apply(cart, reorder.plan_replace(cart.read, cart.items(), 1, g0, pw(cart)))
    # ALPHA's place now has a 0-unit game followed by a gap with ALPHA's 8 units: a game with a save does not
    # fit in the game's own place
    with pytest.raises(AddGameError):
        reorder.plan_replace(cart.read, cart.items(), 1, small_with_save, pw(cart))
