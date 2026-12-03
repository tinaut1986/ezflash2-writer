"""A cart in memory for the tests, so they need neither the writer nor a copy of anyone's cart.

- rom(): a made-up GBA ROM that passes the app's checks (logo start, 0x96, title, code, checksum), with
  random-looking contents, an optional save library ID and FF padding at the end, as dumps have.
- blank_cart(loader): a 32 MiB EZ-Flash II image with only item 0: a stand-in for the EZLoader (header,
  password table at 0x15BF0 found through the pointer table at 0x7308, name table at 0xFA00), or the
  project's own loader installed over it the way the app does it.
- FakeCart: what the editing code reads and writes (read, items, SRAM). With the nor_flash fixture the
  flash behaves like the real NOR flash: an erase sets a 128 KiB block to FF, programming can only turn
  bits from 1 to 0 (asking for a 0 -> 1 change fails the test, as it would fail on the cart).
"""
import random
from types import SimpleNamespace

from ezflash2 import gaps, own_loader
from ezflash2.addgame import CART_BYTES, NAME_TABLE, NAME_TABLE_END, PW_MAGIC, PW_PTR_TABLE
from ezflash2.cart import BLOCK, HEADER_LOGO, items_from_image
from ezflash2.flash import ERASE, PACKET

LOADER_SIZE = 0x18000           # 96 KiB, as on the owner's cart
EZ_PW = 0x15BF0                 # where this EZLoader keeps its password table
SRAM_BYTES = 0x40000
SAVE_IDS = {'SRAM': b'SRAM_V113', None: b''}


def checksum(h):
    return (-sum(h[0xA0:0xBD]) - 0x19) & 0xFF


def _header(img, title, code):
    img[0:4] = (0xEA00002E).to_bytes(4, 'little')                 # b 0xC0, as real headers start
    img[4:4 + len(HEADER_LOGO)] = HEADER_LOGO
    img[0xA0:0xAC] = title.encode('ascii')[:12].ljust(12, b'\0')
    img[0xAC:0xB0] = code.encode('ascii')[:4].ljust(4, b'\0')
    img[0xB0:0xB2] = b'01'
    img[0xB2] = 0x96
    img[0xB3:0xBD] = bytes(10)
    img[0xBD] = checksum(img)
    img[0xBE:0xC0] = b'\0\0'


def rom(title, code, data_size, save=None, padding=0x2000, seed=None):
    """A ROM of data_size bytes of contents plus `padding` FF bytes (trimmed away when it is prepared)."""
    r = random.Random(seed if seed is not None else title)
    img = bytearray(r.randbytes(data_size))
    _header(img, title, code)
    sid = SAVE_IDS[save]
    if sid:
        img[0x1000:0x1000 + len(sid)] = sid
    img[-1] = 0x42                                                   # contents end here, before the padding
    return bytes(img) + b'\xff' * padding


def ezloader_item():
    """Item 0 as the EZLoader has it: loader flags, last item of an empty list, its pointer table pointing
    to an untouched (FF) password table, an empty name table."""
    img = bytearray(random.Random('EZLoader').randbytes(LOADER_SIZE))
    img[NAME_TABLE:NAME_TABLE_END] = b'\xff' * (NAME_TABLE_END - NAME_TABLE)
    img[EZ_PW:EZ_PW + 0x200] = b'\xff' * 0x200
    t = PW_PTR_TABLE + 0x10
    img[t:t + 8] = PW_MAGIC.to_bytes(4, 'little') + (0x08000000 + EZ_PW).to_bytes(4, 'little')
    _header(img, 'EZLoader', 'EZLD')
    img[0xB4] = 0x80
    img[0xB5] = 0xC0
    img[0xB8:0xBA] = (LOADER_SIZE // BLOCK).to_bytes(2, 'little')
    img[0xBD] = checksum(img)
    img[0xBE] = 0xCF                                                 # last item
    img[0xBF] = 0x1B
    return bytes(img)


def blank_cart(loader='ezloader'):
    img = bytearray(b'\xff' * CART_BYTES)
    img[:LOADER_SIZE] = ezloader_item()
    if loader == 'own':
        read = reader(img)
        img = bytearray(gaps.apply_to_image(bytes(img), own_loader.plan_install(read, items_from_image(img))))
    return bytes(img)


def reader(img):
    return lambda off, n: bytes(img[off:off + n])


class FakeCart:
    SRAM_BYTES = SRAM_BYTES

    def __init__(self, image, sram=None):
        self.image = bytearray(image)
        self.sram = bytearray(sram if sram is not None else b'\xff' * SRAM_BYTES)
        self.w = SimpleNamespace(open_fw=True)
        self.erased = []
        self.size = len(self.image)       # like cart.EZCart.size

    def read(self, off, n):
        return bytes(self.image[off:off + n])

    def items(self):
        return items_from_image(self.image)

    def menu_names(self, count):
        from ezflash2.addgame import NAME_TABLE, NAME_TABLE_END
        recs = gaps._records(bytes(self.image[NAME_TABLE:NAME_TABLE_END]))
        return [r[2:].decode('ascii', 'replace') for r in recs[:count]]

    def read_sram(self, progress=None):
        return bytes(self.sram)

    def write_sram(self, offset, data, progress=None):
        self.sram[offset:offset + len(data)] = data


class NorFlasher:
    """Stands in for flash.Flasher on a FakeCart."""

    def __init__(self, cart):
        self.c = cart

    def write_mode(self):
        pass

    def read_mode(self):
        pass

    def erase_block(self, block, timeout=15.0):
        self.c.image[block * ERASE:(block + 1) * ERASE] = b'\xff' * ERASE
        self.c.erased.append(block)
        return 0.0

    def program(self, off, data):
        if off % PACKET or len(data) % PACKET or not data:
            raise ValueError('program() needs 64-byte aligned offset and length')
        old = int.from_bytes(self.c.image[off:off + len(data)], 'big')
        new = int.from_bytes(data, 'big')
        if old & new != new:
            raise AssertionError(f'programming at 0x{off:07X} would need an erase (a 0 bit asked to become 1)')
        self.c.image[off:off + len(data)] = data
