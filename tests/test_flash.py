"""rewrite_block on a flash whose erase sometimes leaves part of the block unerased (seen on a real cart:
"El bloque 0x84 no ha quedado vacío tras borrarlo")."""
import pytest

from cartsim import FakeCart, NorFlasher, blank_cart
from ezflash2 import flash
from ezflash2.flash import ERASE, FlashError, rewrite_block


class FlakyFlasher(NorFlasher):
    """Erasing block `bad` leaves one byte unerased the first `fails` times."""
    fails, bad = 1, 0x84

    def erase_block(self, block, timeout=15.0):
        super().erase_block(block, timeout)
        if block == self.bad and FlakyFlasher.fails:
            FlakyFlasher.fails -= 1
            self.c.image[block * ERASE + 0x1234] = 0x00


@pytest.fixture
def cart(monkeypatch):
    monkeypatch.setattr(flash, 'Flasher', FlakyFlasher)
    return FakeCart(blank_cart('own'))


def test_an_erase_that_leaves_bytes_is_sent_again(cart):
    FlakyFlasher.fails = 1
    new = bytes(range(256)) * (ERASE // 256)
    assert rewrite_block(cart, 0x84, new) == 1
    assert cart.read(0x84 * ERASE, ERASE) == new
    assert cart.erased == [0x84, 0x84]


def test_a_block_that_never_erases_says_where(cart):
    FlakyFlasher.fails = 99
    with pytest.raises(FlashError, match=r'0x84.*3 veces.*1 bytes.*0x1081234'):
        rewrite_block(cart, 0x84, b'\x00' * ERASE)
    assert cart.erased == [0x84] * 3
