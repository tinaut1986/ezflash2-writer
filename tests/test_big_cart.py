"""Carts bigger than 32 MiB (512 Mbit / 1 Gbit, issue #13): the size is found by reading only, and writing
past the first 32 MiB moves the page window first, as EZClient does (docs/protocol.md)."""
import json

import pytest

from cartsim import FakeCart, blank_cart, checksum, rom
from ezflash2 import addgame, draft, edit, own_loader, save
from ezflash2.addgame import AddGameError
from ezflash2.cart import PAGE, count_pages, items_from_image
from ezflash2.flash import ERASE, Flasher, FlashError, rewrite_block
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


def big_cart(loader='ezloader'):
    """64 MiB: the loader, game A up to 32 MiB, game B just past it."""
    img = bytearray(blank_cart(loader)) + bytearray(b'\xff' * PAGE)
    first = items_from_image(img)[0]
    img[0xBE] = 0xCE
    a_off = first.size
    img[a_off:a_off + 0xC0] = header('GAMEA', 'AAAE', PAGE - a_off, False)
    img[PAGE:PAGE + 0xC0] = header('GAMEB', 'BBBE', 0x100000, True)
    c = FakeCart(bytes(img))
    assert [(it.title, it.offset) for it in c.items()[1:]] == [('GAMEA', a_off), ('GAMEB', PAGE)]
    return c


def draft_of(c):
    return draft.Draft(c.items(), c.menu_names(len(c.items()) - 1), c.size)


def test_a_game_past_32_mib_is_replaced(nor_flash):
    c = big_cart()
    d = draft_of(c)
    new = addgame.prepare(rom('NEW', 'NEWE', 0x40000, 'SRAM'), 'Nuevo')
    d.replace(1, new)                                               # written at 32 MiB
    save.write(c, save.plan(c, d))
    assert [it.title for it in c.items()[1:]][-1] == 'NEW' and c.items()[-1].offset == PAGE
    assert c.read(PAGE, len(new.image)) == new.image
    assert min(b for b in c.erased if b) == PAGE // ERASE           # nothing between, and block 0 (the list)


def test_a_game_is_added_past_32_mib(nor_flash):
    c = big_cart()
    d = draft_of(c)
    d.add(addgame.prepare(rom('NEW', 'NEWE', 0x40000, 'SRAM'), 'Nuevo'))
    save.write(c, save.plan(c, d))
    assert [it.title for it in c.items()[1:]] == ['GAMEA', 'GAMEB', 'NEW']
    assert c.items()[-1].offset == PAGE + 0x100000


def test_nothing_goes_past_the_end_of_the_cart(nor_flash):
    c = big_cart()
    d = draft_of(c)
    with pytest.raises(AddGameError, match='No cabe'):
        d.add(addgame.prepare(rom('HUGE', 'HUGE', PAGE - 0x80000, 'SRAM'), 'Enorme'))
    with pytest.raises(FlashError, match='fuera de la tarjeta'):
        rewrite_block(c, 2 * PAGE // ERASE, b'\0' * ERASE)
    assert c.erased == []


def test_a_full_backup_is_put_back_past_32_mib(nor_flash, tmp_path):
    c = big_cart()
    image = bytearray(c.image)
    image[PAGE + 0x200] ^= 0xFF                                     # differs only past 32 MiB
    folder = tmp_path / 'copia'
    folder.mkdir()
    (folder / 'cart.bin').write_bytes(bytes(image))
    (folder / 'contents.json').write_text(json.dumps({'items': []}))
    edit.restore_backup(c, folder, tmp_path / 'snaps', len(image))
    assert c.image == image and c.erased == [PAGE // ERASE]


def test_the_own_loader_is_only_for_lists_within_32_mib(nor_flash):
    assert own_loader.fits(FakeCart(blank_cart('own')).items())
    assert not own_loader.fits(big_cart().items())
    c = FakeCart(blank_cart('own') + b'\xff' * PAGE)               # a 64 MiB cart with the own loader
    d = draft_of(c)
    with pytest.raises(AddGameError, match='No cabe'):              # its drafts stop at 32 MiB
        d.add(addgame.prepare(rom('HUGE', 'HUGE', PAGE - 0x10000, 'SRAM'), 'Enorme'))
    c = big_cart()
    d = draft_of(c)
    d.rename(1, 'Juego A')
    with pytest.raises(AddGameError, match='cargador propio'):      # nor is it put on a list that needs more
        save.plan(c, d, install_loader=True)
    assert c.erased == []


def test_removing_the_game_past_32_mib_only_shortens_the_list(nor_flash):
    c = big_cart()
    d = draft_of(c)
    d.remove(1)                                                     # last: the list just ends after A
    save.write(c, save.plan(c, d))
    assert [it.title for it in c.items()[1:]] == ['GAMEA'] and c.erased == [0]


# --- the flash commands -----------------------------------------------------------------------------------------

class Bus:
    """A cart and writer that only record what Flasher sends: the page register, erases and programs."""

    def __init__(self, size):
        self.size, self.page, self.log = size, 0, []
        self.w = self
        self.dev = self
        self.open_fw = True

    def select_page(self, page):
        self.page = page
        self.log.append(('page', page))

    def _reg(self, hw, value):
        self.log.append(('reg', value))

    def amd_reset(self):
        pass

    def erase(self, block, n, timeout_per_block):
        self.log.append(('erase', self.page, block))
        return True, 0, 0

    def cmd(self, data, settle=None):
        hw = data[1] | data[2] << 8 | data[3] << 16
        self.log.append(('program', self.page, hw * 2))

    def write(self, ep, data, timeout):
        pass


def test_erase_and_program_go_through_the_page_window():
    bus = Bus(4 * PAGE)
    f = Flasher(bus)
    f.write_mode()
    f.erase_block(3 * PAGE // ERASE + 5)
    f.program(3 * PAGE + 0x8000, b'\0' * 0x8000)
    f.program(PAGE - 0x40, b'\0' * 0x80)                            # split at the page's end
    assert [x for x in bus.log if x[0] != 'reg'] == [
        ('page', 3), ('erase', 3, 5), ('program', 3, 0x8000),
        ('page', 0), ('program', 0, PAGE - 0x40), ('page', 1), ('program', 1, 0)]
    k = bus.log.index(('page', 3))
    assert bus.log[k + 1] == ('reg', 0x15FF)                         # back in write mode after the move


def test_a_write_past_the_end_of_the_cart_is_refused():
    f = Flasher(Bus(PAGE))                                          # a 256 Mbit cart: page 1 would be page 0
    with pytest.raises(FlashError, match='fuera de la tarjeta'):
        f.erase_block(PAGE // ERASE)
