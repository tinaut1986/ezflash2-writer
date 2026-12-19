"""List edits on a made-up cart (cartsim.py), with the EZLoader stand-in and with the own loader: preparing a
game, appending it, removing a game (it becomes a gap), adding into a gap, compacting, snapshots and their
restore, restoring a full backup, installing the own loader. Run: python -m pytest tests"""
import dataclasses

import pytest

from cartsim import EZ_PW, LOADER_SIZE, FakeCart, blank_cart, checksum, reader, rom
from ezflash2 import addgame, backup, edit, gaps, own_loader, remove
from ezflash2.addgame import CART_BYTES, NAME_TABLE, NAME_TABLE_END, AddGameError
from ezflash2.cart import items_from_image
from ezflash2.flash import ERASE

LOADERS = ['ezloader', 'own']


def names(img):
    return [r[2:].decode() for r in gaps._records(bytes(img[NAME_TABLE:NAME_TABLE_END]))]


def body(img, it):
    """An item's bytes after its header (what must stay intact when it moves or its neighbours change)."""
    return bytes(img[it.offset + 0xC0:it.offset + it.size])


GAMES = [('ALPHA', 'AAAE', 100 * 1024, 'SRAM'),       # 128 KiB once prepared, 32 KiB save
         ('BRAVO', 'BBBE', 200 * 1024, 'SRAM'),       # 224 KiB, 32 KiB save
         ('CHARLIE', 'CCCE', 60 * 1024, None)]        # 64 KiB, no save


def prepared(k):
    title, code, size, save = GAMES[k]
    return addgame.prepare(rom(title, code, size, save), f'Juego {title.title()}')


@pytest.fixture(params=LOADERS)
def loader(request):
    return request.param


@pytest.fixture
def full_cart(loader, nor_flash):
    """A cart with the three games appended by addgame.append, as the app adds them; its SRAM starts with a
    pattern so that what gets cleared or moved shows."""
    c = FakeCart(blank_cart(loader), sram=bytes(range(256)) * 1024)
    for k in range(len(GAMES)):
        addgame.append(c, prepared(k), c.items())
    return c


def with_saves(c):
    """Each game's save area filled with its own byte (1, 2, ...), so a save that moves can be followed."""
    o = 0
    for k, x in enumerate(c.items()[1:], 1):
        n = x.save_units * 0x1000
        c.sram[o:o + n] = bytes([k]) * n
        o += n
    return c


def pw_of(cart):
    return addgame.password_table(cart)


# --- preparing a game -----------------------------------------------------------------------------

def test_prepare_trims_and_sets_the_header():
    g = prepared(0)
    assert len(g.image) == 128 * 1024                   # 100 KiB of contents -> 4 blocks of 32 KiB
    h = g.image
    assert h[0xB8] | h[0xB9] << 8 == 4
    assert (h[0xBA], h[0xBC]) == (8, 1) and g.save == 'SRAM'     # 32 KiB of SRAM save
    assert h[0xBD] == checksum(h) and h[0xBE] == 0xCF
    assert (g.title, g.code, g.name) == ('ALPHA', 'AAAE', 'Juego Alpha')
    nosave = prepared(2)
    assert (nosave.image[0xBA], nosave.save) == (0, 'ninguna')


def test_prepare_cleans_the_menu_name():
    r = rom('DELTA', 'DDDE', 40 * 1024)
    assert addgame.prepare(r, 'Pokémon ¡Rojo!').name == 'Pokmon Rojo!'
    assert addgame.prepare(r, '   ').name == 'DELTA'              # nothing left: the ROM's title
    assert len(addgame.prepare(r, 'x' * 40).name) == 30


def test_prepare_refuses_what_is_not_a_rom():
    with pytest.raises(AddGameError):
        addgame.prepare(b'\0' * 0x400, 'x')
    with pytest.raises(AddGameError):
        addgame.prepare(rom('E', 'EEEE', 0x400)[:0x80], 'x')


# --- appending --------------------------------------------------------------------------------------

def test_append_builds_the_list(full_cart, loader):
    c = full_cart
    it = c.items()
    assert [x.title for x in it] == ['EZLoader' if loader == 'ezloader' else it[0].title, 'ALPHA', 'BRAVO', 'CHARLIE']
    assert all(x.header_ok for x in it)
    assert [x.last for x in it] == [False, False, False, True]
    assert it[1].offset == LOADER_SIZE
    assert all(it[k].offset == it[k - 1].offset + it[k - 1].size for k in range(1, len(it)))
    assert names(c.image) == ['Juego Alpha', 'Juego Bravo', 'Juego Charlie']
    for k in range(3):
        assert body(c.image, it[k + 1]) == prepared(k).image[0xC0:]
    if loader == 'ezloader':
        assert c.image[EZ_PW:EZ_PW + 24] == b'\0' * 24           # no password for any of them
        assert c.image[EZ_PW + 24:EZ_PW + 32] == b'\xff' * 8
    # each new game's save area was emptied, the rest of the SRAM left alone
    assert c.sram[:16 * 0x1000] == b'\xff' * (16 * 0x1000)
    assert c.sram[16 * 0x1000:] == (bytes(range(256)) * 1024)[16 * 0x1000:]


def test_a_cart_pulled_out_while_adding_is_noticed_at_once(full_cart, monkeypatch):
    """After two 32 KiB pieces the cart is gone: writes go nowhere and reads give FF. The append stops at the
    next piece (not after the whole game), and the list is left as it was."""
    from cartsim import NorFlasher
    c = full_cart
    before = c.items()
    pieces = []
    real = NorFlasher.program

    def program(self, off, data):
        pieces.append(off)
        if len(pieces) <= 2:
            real(self, off, data)
    monkeypatch.setattr(NorFlasher, 'program', program)
    with pytest.raises(addgame.FlashError):
        addgame.append(c, addgame.prepare(rom('DELTA', 'DDDE', 300 * 1024, 'SRAM'), 'Delta'), before)
    assert len(pieces) == 3
    assert [(it.offset, it.title) for it in c.items()] == [(it.offset, it.title) for it in before]


def test_append_refuses_when_it_does_not_fit(full_cart):
    c = full_cart
    it = c.items()
    near_end = it[:-1] + [dataclasses.replace(it[-1], offset=CART_BYTES - 0x10000, size=0x8000)]
    with pytest.raises(AddGameError):
        addgame.plan(c, prepared(1), near_end)
    no_saves_left = it[:-1] + [dataclasses.replace(it[-1], save_units=60)]
    with pytest.raises(AddGameError):
        addgame.plan(c, prepared(0), no_saves_left)            # 16 + 60 + 8 units > 63


# --- gaps -------------------------------------------------------------------------------------------

def test_remove_makes_a_gap_and_nothing_moves(full_cart):
    c = full_cart
    before, it = bytes(c.image), c.items()
    p = gaps.plan_remove(c.read, it, 1, pw_of(c))
    assert bytes(gaps.apply_to_image(before, p)) == gaps.apply_to_image(before, p)
    gaps.apply(c, p)
    assert bytes(c.image) == gaps.apply_to_image(before, p)         # written exactly as planned
    new = c.items()
    assert [x.title for x in new][1:] == ['(LIBRE)', 'BRAVO', 'CHARLIE']
    assert [(x.offset, x.size) for x in new] == [(x.offset, x.size) for x in it]
    assert new[1].is_gap and new[1].header_ok and new[1].save_units == it[1].save_units
    assert names(c.image) == ['(libre)', 'Juego Bravo', 'Juego Charlie']
    assert bytes(c.image[it[2].offset:]) == before[it[2].offset:]
    assert p.blocks() == sorted({0, it[1].offset // ERASE})


def test_removing_next_to_a_gap_merges_them(full_cart):
    c = full_cart
    gaps.apply(c, gaps.plan_remove(c.read, c.items(), 1, pw_of(c)))
    it = c.items()
    gaps.apply(c, gaps.plan_remove(c.read, it, 2, pw_of(c)))
    new = c.items()
    assert [x.title for x in new][1:] == ['(LIBRE)', 'CHARLIE']
    assert new[1].size == it[1].size + it[2].size and new[1].save_units == 16
    assert names(c.image) == ['(libre)', 'Juego Charlie']


def test_removing_the_last_game_ends_the_list(full_cart):
    c = full_cart
    it = c.items()
    gaps.apply(c, gaps.plan_remove(c.read, it, 3, pw_of(c)))
    new = c.items()
    assert [x.title for x in new][1:] == ['ALPHA', 'BRAVO'] and [x.last for x in new] == [False, False, True]
    assert names(c.image) == ['Juego Alpha', 'Juego Bravo']


def test_a_smaller_game_goes_into_the_gap(full_cart):
    c = full_cart
    it = c.items()
    gaps.apply(c, gaps.plan_remove(c.read, it, 2, pw_of(c)))       # BRAVO: 224 KiB, 32 KiB of save
    small = prepared(2)                                            # 64 KiB, no save
    p = gaps.plan_add(c.read, c.items(), small, pw_of(c))
    assert p is not None and p.offset == it[2].offset and p.gap_left == it[2].size - len(small.image)
    gaps.apply(c, p)
    new = c.items()
    assert [x.title for x in new][1:] == ['ALPHA', 'CHARLIE', '(LIBRE)', 'CHARLIE']
    assert new[3].size == p.gap_left and new[3].save_units == 8        # the gap keeps the save space
    assert new[4].offset == it[3].offset                               # nothing after it moved
    assert names(c.image) == ['Juego Alpha', 'Juego Charlie', '(libre)', 'Juego Charlie']
    assert body(c.image, new[2]) == small.image[0xC0:]


def test_an_exact_fit_takes_the_whole_gap_and_clears_its_save(full_cart):
    c = full_cart
    gaps.apply(c, gaps.plan_remove(c.read, c.items(), 1, pw_of(c)))
    c.sram[:0x8000] = b'\x33' * 0x8000                              # an old save is still there
    p = gaps.plan_add(c.read, c.items(), prepared(0), pw_of(c))
    assert p.gap_left == 0 and p.sram_clear == (0, 0x8000)
    gaps.apply(c, p)
    assert [x.title for x in c.items()][1:] == ['ALPHA', 'BRAVO', 'CHARLIE']
    assert c.sram[:0x8000] == b'\xff' * 0x8000


def test_no_gap_big_enough_means_append(full_cart):
    assert gaps.plan_add(full_cart.read, full_cart.items(), prepared(1), pw_of(full_cart)) is None


# --- moving removes and compaction --------------------------------------------------------------------

@pytest.mark.parametrize('i', [1, 2, 3])
def test_compose_removes_any_game_and_moves_the_rest(full_cart, i):
    c = with_saves(full_cart)
    img, it, sram = bytes(c.image), c.items(), bytes(c.sram)
    r = remove.compose(img, it, i, pw_of(c), sram)
    new = items_from_image(r.image + b'\xff' * 256)
    kept = [x for k, x in enumerate(it) if k != i]
    assert [x.title for x in new] == [x.title for x in kept]
    assert [x.last for x in new] == [False] * (len(new) - 1) + [True]
    for nx, ox in zip(new[1:], kept[1:]):
        assert body(r.image, nx) == body(img, ox)
    assert names(r.image) == [n for k, n in enumerate(names(img)) if k != i - 1]
    # saves: the later games' saves come down by the removed one's size
    offs, o = {}, 0
    for k, x in enumerate(it[1:], 1):
        offs[k], o = o, o + x.save_units * 0x1000
    out = r.sram if r.sram is not None else sram
    o = 0
    for k, x in enumerate(it[1:], 1):
        if k == i:
            continue
        n = x.save_units * 0x1000
        assert out[o:o + n] == sram[offs[k]:offs[k] + n]
        o += n
    assert (r.sram is None) == (it[i].save_units == 0)
    if r.sram is not None:                  # the space freed at the end of the used saves is emptied
        used = sum(x.save_units for x in it[1:]) * 0x1000
        n = it[i].save_units * 0x1000
        assert out[used - n:used] == b'\xff' * n


def test_compaction_closes_every_gap(full_cart):
    """What the app's Compactar does: remove.compose on each gap, the last first, then write what changed."""
    c = full_cart
    for k in (2, 1):                                     # BRAVO, then ALPHA: one merged gap at the start
        gaps.apply(c, gaps.plan_remove(c.read, c.items(), k, pw_of(c)))
    c.sram[0x10000:0x11000] = b'\x77' * 0x1000           # (past every save: must not move)
    image, items, sram = bytes(c.image), c.items(), bytes(c.sram)
    charlie = body(image, items[2])
    new, new_sram, cur = image, sram, items
    for k in [k for k, x in enumerate(items) if k >= 1 and x.is_gap][::-1]:
        r = remove.compose(new, cur, k, pw_of(c), new_sram)
        new = r.image + image[len(r.image):]
        new_sram = r.sram if r.sram is not None else new_sram
        cur = items_from_image(new)
    res = remove.RemoveResult(new[:r.region_end], r.region_end, new_sram if new_sram != sram else None, None)
    remove.apply(c, image, res)
    out = c.items()
    assert [x.title for x in out][1:] == ['CHARLIE'] and out[1].offset == LOADER_SIZE and out[1].last
    assert body(c.image, out[1]) == charlie
    assert names(c.image) == ['Juego Charlie']
    assert bytes(c.sram[0x10000:0x11000]) == b'\x77' * 0x1000


# --- snapshots ----------------------------------------------------------------------------------------

def test_snapshot_and_restore(full_cart, tmp_path):
    c = full_cart
    before, sram = bytes(c.image), bytes(c.sram)
    p = gaps.plan_remove(c.read, c.items(), 2, pw_of(c))
    snap = edit.snapshot(c, p.blocks(), tmp_path, 'antes de quitar BRAVO', with_sram=True)
    assert edit.describe_snapshot(snap) == ('antes de quitar BRAVO', len(p.blocks()), True)
    gaps.apply(c, p)
    c.sram[:0x100] = b'\0' * 0x100
    assert bytes(c.image) != before
    assert edit.restore_snapshot(c, snap) == len(p.blocks()) + 1        # every block and the SRAM
    assert bytes(c.image) == before and bytes(c.sram) == sram
    assert edit.restore_snapshot(c, snap) == 0                          # nothing left to change


# --- full backups and their restore -------------------------------------------------------------------

def full_backup_of(c, tmp_path):
    c.present = True
    return backup.backup(tmp_path / 'copias', CART_BYTES, cart=c)


def test_restore_backup_rewrites_only_what_changed(full_cart, tmp_path):
    c = with_saves(full_cart)
    (tmp_path / 'copias').mkdir()
    folder = full_backup_of(c, tmp_path)
    before, sram = bytes(c.image), bytes(c.sram)
    p = gaps.plan_remove(c.read, c.items(), 2, pw_of(c))
    gaps.apply(c, p)
    c.sram[:0x100] = b'\0' * 0x100
    edited, edited_sram = bytes(c.image), bytes(c.sram)
    c.erased.clear()
    res = edit.restore_backup(c, folder, tmp_path / 'snaps', CART_BYTES)
    assert bytes(c.image) == before and bytes(c.sram) == sram
    assert res['sram'] and sorted(c.erased) == sorted(set(p.blocks())) and res['blocks'] == len(c.erased)
    # the snapshot taken first holds the cart as it was before the restore: it undoes it
    assert edit.describe_snapshot(res['snapshot'])[1:] == (res['blocks'], True)
    edit.restore_snapshot(c, res['snapshot'])
    assert bytes(c.image) == edited and bytes(c.sram) == edited_sram


def test_restore_backup_on_the_same_cart_writes_nothing(full_cart, tmp_path):
    (tmp_path / 'copias').mkdir()
    folder = full_backup_of(full_cart, tmp_path)
    full_cart.erased.clear()
    res = edit.restore_backup(full_cart, folder, tmp_path / 'snaps', CART_BYTES)
    assert res == {'blocks': 0, 'sram': False, 'snapshot': None} and not full_cart.erased
    assert not (tmp_path / 'snaps').exists()


def test_restore_backup_refuses_a_damaged_copy(full_cart, tmp_path):
    (tmp_path / 'copias').mkdir()
    folder = full_backup_of(full_cart, tmp_path)
    img = bytearray((folder / 'cart.bin').read_bytes())
    img[0x30000] ^= 1
    (folder / 'cart.bin').write_bytes(img)
    before = bytes(full_cart.image)
    with pytest.raises(AddGameError):
        edit.restore_backup(full_cart, folder, tmp_path / 'snaps', CART_BYTES)
    (folder / 'cart.bin').write_bytes(img[:ERASE + 5])
    with pytest.raises(AddGameError):
        edit.load_backup(folder, CART_BYTES, full_cart.SRAM_BYTES)
    assert bytes(full_cart.image) == before


def test_restore_backup_can_be_cancelled_while_comparing(full_cart, tmp_path):
    (tmp_path / 'copias').mkdir()
    folder = full_backup_of(full_cart, tmp_path)
    full_cart.image[ERASE:2 * ERASE] = b'\0' * ERASE
    edited = bytes(full_cart.image)
    with pytest.raises(AddGameError):
        edit.restore_backup(full_cart, folder, tmp_path / 'snaps', CART_BYTES, cancelled=lambda: True)
    assert bytes(full_cart.image) == edited and not (tmp_path / 'snaps').exists()


def test_two_snapshots_in_the_same_second(full_cart, tmp_path, monkeypatch):
    import datetime

    class Clock(datetime.datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime.datetime(2026, 12, 3, 13, 42, 39)
    monkeypatch.setattr(edit.datetime, 'datetime', Clock)
    a = edit.snapshot(full_cart, [0], tmp_path, 'uno')
    b = edit.snapshot_from_image(bytes(full_cart.image), [1], tmp_path, 'dos')
    assert (a.name[-6:], b.name[-8:]) == ('134239', '134239-2')
    assert edit.list_snapshots(tmp_path) == [a, b]


def test_old_snapshots_are_pruned(tmp_path, monkeypatch):
    for k in range(4):
        (tmp_path / f'ezflash2-instantanea-2026-12-0{k + 1}_120000').mkdir()
        (tmp_path / f'ezflash2-instantanea-2026-12-0{k + 1}_120000' / 'instantanea.json').write_text('{}')
    (tmp_path / 'otra-carpeta').mkdir()
    gone = edit.prune_snapshots(tmp_path, 2)
    assert [p.name[-17:-7] for p in gone] == ['2026-12-01', '2026-12-02']
    assert [p.name[-17:-7] for p in edit.list_snapshots(tmp_path)] == ['2026-12-03', '2026-12-04']
    assert (tmp_path / 'otra-carpeta').is_dir()


# --- the own loader -----------------------------------------------------------------------------------

def test_own_loader_takes_the_ezloaders_place(nor_flash):
    c = FakeCart(blank_cart('ezloader'))
    for k in range(len(GAMES)):
        addgame.append(c, prepared(k), c.items())
    before, it = bytes(c.image), c.items()
    assert not own_loader.is_current(c.read, it[0])
    p = own_loader.plan_install(c.read, it)
    assert p.blocks() == [0]
    gaps.apply(c, p)
    new = c.items()
    h = c.image[:0xC0]
    assert own_loader.is_own(new[0]) and new[0].header_ok and h[0xBD] == checksum(h)
    assert (h[0xB4], h[0xBF]) == (0x80, 0x1B)
    assert [(x.offset, x.size) for x in new] == [(x.offset, x.size) for x in it]
    assert c.image[NAME_TABLE:NAME_TABLE_END] == before[NAME_TABLE:NAME_TABLE_END]
    assert bytes(c.image[it[1].offset:]) == before[it[1].offset:]
    assert own_loader.is_current(c.read, new[0])
    assert addgame.password_table(c) is None


def test_password_table_of_another_ezloader_build(full_cart):
    """Some EZLoader builds keep the magic/pointer pair elsewhere (Clementis's cart: magic at 0x7220)."""
    from ezflash2.addgame import PW_PTR_TABLE, password_table
    if password_table(full_cart) is None:
        return                                  # the own loader has no password table
    img = bytearray(full_cart.image)
    pair = bytes(img[PW_PTR_TABLE + 0x10:PW_PTR_TABLE + 0x18])
    img[PW_PTR_TABLE + 0x10:PW_PTR_TABLE + 0x18] = b'\xff' * 8
    img[0x7220:0x7228] = pair
    assert password_table(FakeCart(bytes(img))) == EZ_PW
