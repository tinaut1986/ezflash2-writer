"""The note of a write in progress (journal.py) and undoing a write that was cut half way, on a made-up cart."""
import datetime

import pytest

from cartsim import FakeCart, blank_cart, rom
from ezflash2 import addgame, edit, gaps, journal

T0 = datetime.datetime(2026, 12, 3, 12, 0, 0)


@pytest.fixture
def cart(nor_flash):
    c = FakeCart(blank_cart('own'), sram=bytes(range(256)) * 1024)
    for k, (title, code) in enumerate((('ALPHA', 'AAAE'), ('BRAVO', 'BBBE'), ('CHARLIE', 'CCCE'))):
        addgame.append(c, addgame.prepare(rom(title, code, (100 + 60 * k) * 1024, 'SRAM'), title), c.items())
    return c


class Cut(Exception):
    pass


def cut_after(monkeypatch, n):
    """The writer stops answering after n block erases (as a hang or an unplugged cable would). Returns a
    function that lets it answer again."""
    from cartsim import NorFlasher
    count = {'n': 0, 'on': True}
    real = NorFlasher.erase_block

    def erase_block(self, block, timeout=15.0):
        if count['on'] and count['n'] == n:
            raise Cut()
        count['n'] += 1
        return real(self, block, timeout)
    monkeypatch.setattr(NorFlasher, 'erase_block', erase_block)
    return lambda: count.update(on=False)


def test_no_note_means_nothing_pending(tmp_path):
    assert journal.pending(tmp_path) is None
    journal.end(tmp_path)                       # ending what was never begun is fine


def test_a_note_without_snapshots_is_dropped(tmp_path):
    """A write that stopped before its first snapshot wrote nothing: nothing to offer."""
    journal.begin(tmp_path, 'remove', 'quitar «BRAVO»', now=T0)
    assert journal.pending(tmp_path) is None
    assert not (tmp_path / journal.NAME).exists()


def test_older_snapshots_are_not_part_of_the_write(cart, tmp_path):
    edit.snapshot(cart, [0], tmp_path, 'una de antes')
    journal.begin(tmp_path, 'compact', 'compactar', now=datetime.datetime.now() + datetime.timedelta(seconds=2))
    assert journal.pending(tmp_path) is None


def test_a_cut_remove_is_undone(cart, tmp_path, monkeypatch):
    before, sram = bytes(cart.image), bytes(cart.sram)
    journal.begin(tmp_path, 'remove', 'quitar «BRAVO»', now=T0)
    p = gaps.plan_remove(cart.read, cart.items(), 2, addgame.password_table(cart))
    assert len(p.blocks()) > 1
    edit.snapshot(cart, p.blocks(), tmp_path, 'antes de quitar BRAVO', with_sram=True)
    replugged = cut_after(monkeypatch, 1)
    with pytest.raises(Cut):
        gaps.apply(cart, p)
    cart.sram[:0x40] = b'\0' * 0x40
    assert bytes(cart.image) != before
    replugged()

    note = journal.pending(tmp_path)
    assert note['label'] == 'quitar «BRAVO»' and len(note['snapshots']) == 1
    assert journal.undo(cart, note) > 0
    assert bytes(cart.image) == before and bytes(cart.sram) == sram


def test_several_snapshots_are_undone_newest_first(cart, tmp_path, monkeypatch):
    """An add of two games takes one snapshot per game; undoing both gives back the cart from before."""
    before = bytes(cart.image)
    journal.begin(tmp_path, 'add', 'añadir', now=T0)
    stamps = iter(['2026-12-03_120001', '2026-12-03_120002'])

    class Clock(datetime.datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime.datetime.strptime(next(stamps), journal.STAMP)
    monkeypatch.setattr(edit.datetime, 'datetime', Clock)
    for title, code in (('DELTA', 'DDDE'), ('ECHO', 'EEEE')):
        g = addgame.prepare(rom(title, code, 90 * 1024, 'SRAM'), title)
        p = addgame.plan(cart, g, cart.items())
        edit.snapshot(cart, addgame.touched_blocks(p), tmp_path, f'antes de añadir {title}')
        addgame.append(cart, g, cart.items())
    note = journal.pending(tmp_path)
    assert [s.name[-6:] for s in note['snapshots']] == ['120002', '120001']
    journal.undo(cart, note)
    assert bytes(cart.image) == before


def test_a_cut_snapshot_restore_is_run_again(cart, tmp_path):
    snap = edit.snapshot(cart, [1, 2], tmp_path, 'antes de algo')
    good = bytes(cart.image)
    cart.image[2 * edit.ERASE:3 * edit.ERASE] = b'\0' * edit.ERASE
    journal.begin(tmp_path, 'restore', 'restaurar una instantánea', redo=snap,
                  now=datetime.datetime.now() + datetime.timedelta(seconds=5))
    note = journal.pending(tmp_path)
    assert note['redo'] == str(snap) and note['snapshots'] == []
    assert journal.undo(cart, note) == 1
    assert bytes(cart.image) == good
    journal.end(tmp_path)
    assert journal.pending(tmp_path) is None


# --- what a cut write left (assess) ---------------------------------------------------------------------

def note_since(tmp_path):
    return journal.pending(tmp_path)


def test_assess_a_cut_remove_says_the_list_changed(cart, tmp_path, monkeypatch):
    journal.begin(tmp_path, 'remove', 'quitar', now=T0)
    p = gaps.plan_remove(cart.read, cart.items(), 2, addgame.password_table(cart))
    edit.snapshot(cart, p.blocks(), tmp_path, 'antes de quitar BRAVO', with_sram=True)
    replugged = cut_after(monkeypatch, 1)
    with pytest.raises(Cut):
        gaps.apply(cart, p)
    replugged()
    found = journal.assess(cart, note_since(tmp_path))
    assert found['state'] == 'list' and found['blocks'] >= 1


def test_assess_a_cut_add_says_only_free_space_changed(cart, tmp_path, monkeypatch):
    """The add stops while the game's pieces go into free space: the list is untouched."""
    from cartsim import NorFlasher
    journal.begin(tmp_path, 'add', 'añadir', now=T0)
    g = addgame.prepare(rom('DELTA', 'DDDE', 300 * 1024, 'SRAM'), 'Delta')
    p = addgame.plan(cart, g, cart.items())
    edit.snapshot(cart, addgame.touched_blocks(p), tmp_path, 'antes de añadir Delta', with_sram=True)
    real, sent = NorFlasher.program, []

    def program(self, off, data):
        sent.append(off)
        if len(sent) <= 3:
            real(self, off, data)
    monkeypatch.setattr(NorFlasher, 'program', program)
    with pytest.raises(addgame.FlashError):
        addgame.append(cart, g, cart.items())        # also clears the new game's save area, after the others
    found = journal.assess(cart, note_since(tmp_path))
    assert found['state'] == 'free' and found['blocks'] >= 1


def test_assess_says_same_when_nothing_was_written(cart, tmp_path):
    journal.begin(tmp_path, 'compact', 'compactar', now=T0)
    edit.snapshot(cart, [0, 3], tmp_path, 'antes de compactar', with_sram=True)
    assert journal.assess(cart, note_since(tmp_path)) == {'state': 'same', 'blocks': 0, 'sram': False}


def test_assess_a_changed_save_counts(cart, tmp_path):
    journal.begin(tmp_path, 'save_import', 'importar', now=T0)
    edit.snapshot(cart, [], tmp_path, 'antes de importar', with_sram=True)
    cart.sram[0x100] ^= 0xFF                          # inside ALPHA's save
    assert journal.assess(cart, note_since(tmp_path))['state'] == 'list'
