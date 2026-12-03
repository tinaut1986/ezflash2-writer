"""Carts bigger than 32 MiB (512 Mbit / 1 Gbit, issue #13), safe part: the size is found by reading only,
everything is read, and nothing is written past the first 32 MiB (refused before anything is written)."""
import json

import pytest

from cartsim import FakeCart, blank_cart, checksum, rom
from ezflash2 import addgame, draft, edit, own_loader, save
from ezflash2.addgame import AddGameError
from ezflash2.cart import PAGE, count_pages, items_from_image
from ezflash2.flash import ERASE, FlashError, rewrite_block
from ezflash2.gui import size_name


# --- the size -------------------------------------------------------------------------------------------------

def probe_of(pages):
    """probe(page) for a cart whose page register wraps after `pages` pages."""
    content = {0: b'LOADER', 1: b'\xff' * 6, 2: b'GAMES2', 3: b'\xff' * 6}
    return lambda page: content[page % pages]


@pytest.mark.parametrize('pages', [1, 2, 4])
def test_the_number_of_pages_comes_from_where_page_0_shows_again(pages):
    assert count_pages(probe_of(pages)) == pages


def test_a_page_0_that_does_not_read_the_same_twice_counts_as_32_mib():
    reads = iter([b'A', b'B', b'C', b'D'])
    assert count_pages(lambda page: next(reads)) == 1


def test_size_names():
    assert [size_name(n * PAGE) for n in (1, 2, 4)] == ['256 Mbit', '512 Mbit', '1 Gbit']


# --- a list past 32 MiB -----------------------------------------------------------------------------------------

def header(title, code, size, last):
    h = bytearray(rom(title, code, 0x1000)[:0xC0])
    h[0xB8:0xBA] = (size // 0x8000).to_bytes(2, 'little')
    h[0xBA] = 8                                                     # 32 KiB of save
    h[0xBD] = checksum(h)
    h[0xBE] = 0xCF if last else 0xCE
    return bytes(h)


def big_cart():
    """64 MiB: the own loader, game A up to 32 MiB, game B just past it."""
    img = bytearray(blank_cart('own')) + bytearray(b'\xff' * PAGE)
    loader = items_from_image(img)[0]
    img[0xBE] = 0xCE
    a_off = loader.size
    img[a_off:a_off + 0xC0] = header('GAMEA', 'AAAE', PAGE - a_off, False)
    img[PAGE:PAGE + 0xC0] = header('GAMEB', 'BBBE', 0x100000, True)
    c = FakeCart(bytes(img))
    assert [(it.title, it.offset) for it in c.items()[1:]] == [('GAMEA', a_off), ('GAMEB', PAGE)]
    return c


def test_a_change_past_32_mib_is_refused_before_anything_is_written(nor_flash):
    c = big_cart()
    d = draft.Draft(c.items(), c.menu_names(2))
    d.replace(1, addgame.prepare(rom('NEW', 'NEWE', 0x40000, 'SRAM'), 'Nuevo'))   # written at 32 MiB
    before = bytes(c.image), bytes(c.sram)
    with pytest.raises(AddGameError, match='32 MB'):
        save.plan(c, d)
    assert (bytes(c.image), bytes(c.sram)) == before and c.erased == []


def test_a_change_within_32_mib_still_works_on_a_big_cart(nor_flash):
    c = big_cart()
    d = draft.Draft(c.items(), c.menu_names(2))
    d.rename(1, 'Juego B')                                          # only the name table, in block 0
    p = save.plan(c, d)
    save.write(c, p)
    assert c.erased == [0] and c.menu_names(2)[1] == 'Juego B'
    assert [it.offset for it in c.items()] == [it.offset for it in d.base]


def test_the_flash_is_never_written_past_32_mib(nor_flash):
    c = big_cart()
    with pytest.raises(FlashError, match='32 MB'):
        rewrite_block(c, PAGE // ERASE, b'\0' * ERASE)
    assert c.erased == []


def test_a_full_backup_is_not_put_back_past_32_mib(nor_flash, tmp_path):
    c = big_cart()
    image = bytearray(c.image)
    image[PAGE + 0x200] ^= 0xFF                                     # differs only past 32 MiB
    folder = tmp_path / 'copia'
    folder.mkdir()
    (folder / 'cart.bin').write_bytes(bytes(image))
    (folder / 'contents.json').write_text(json.dumps({'items': []}))
    with pytest.raises(AddGameError, match='32 MB'):
        edit.restore_backup(c, folder, tmp_path / 'snaps', len(image))
    assert c.erased == [] and not (tmp_path / 'snaps').exists()


def test_the_own_loader_is_only_for_lists_within_32_mib():
    assert own_loader.fits(FakeCart(blank_cart('own')).items())
    assert not own_loader.fits(big_cart().items())


def test_removing_the_game_past_32_mib_only_shortens_the_list(nor_flash):
    c = big_cart()
    d = draft.Draft(c.items(), c.menu_names(2))
    d.remove(1)                                                     # last: the list just ends after A
    save.write(c, save.plan(c, d))
    assert [it.title for it in c.items()[1:]] == ['GAMEA'] and c.erased == [0]
