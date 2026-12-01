"""Install the project's own GBA loader (loader/, built into own_loader.gba) as item 0 of the cart.

It takes the EZLoader's place and size, so no game moves: the item keeps its size (96 KiB on the owner's
cart), the loader's code goes at the start, the menu name table stays at 0xFA00 (the loader reads it there),
and the header gets the loader flags (0xB4 = 0x80, 0xBF = 0x1B) and a valid checksum, so the GBA boots it
at power-on. The own loader has no password table: games start without asking.

Before the first install the EZLoader item is copied to %LOCALAPPDATA%\\EZFlash2Writer\\ezloader_original\\,
and the usual snapshot of block 0 is taken, so it can always be put back ("Restaurar instantánea").
"""
import hashlib
import pathlib

from .addgame import NAME_TABLE, NAME_TABLE_END, AddGameError
from .cart import BLOCK
from .firmware import store_dir
from .gaps import Plan
from .i18n import tr

OWN_CODE = 'EZL2'
IMAGE = pathlib.Path(__file__).resolve().parent / 'own_loader.gba'


def is_own(item0):
    return item0.code == OWN_CODE


def loader_bytes():
    return IMAGE.read_bytes()


def is_current(read, item0):
    """True when item 0 is already this version of the own loader (code, header and padding up to the
    name table as item_image would write them)."""
    return is_own(item0) and read(0, NAME_TABLE) == item_image(read, item0)[:NAME_TABLE]


def item_image(read, item0):
    """New contents of item 0: our loader + the current name table, same size and list flag."""
    code = loader_bytes()
    size = item0.size
    if size < NAME_TABLE_END or len(code) > NAME_TABLE:
        raise AddGameError(tr('El elemento 0 de la tarjeta es demasiado pequeño para el cargador propio.'))
    img = bytearray(b'\xff' * size)
    img[:len(code)] = code
    img[NAME_TABLE:NAME_TABLE_END] = read(NAME_TABLE, NAME_TABLE_END - NAME_TABLE)
    img[0xB4] = 0x80                     # loader item, as the EZLoader
    img[0xB5] = 0xC0
    img[0xB6:0xB8] = b'\0\0'
    img[0xB8:0xBA] = (size // BLOCK).to_bytes(2, 'little')
    img[0xBA:0xBC] = b'\0\0'
    img[0xBC] = 0
    img[0xBD] = (-sum(img[0xA0:0xBD]) - 0x19) & 0xFF
    img[0xBE] = read(0xBE, 1)[0]         # keep "more items follow" / "last"
    img[0xBF] = 0x1B
    return bytes(img)


def plan_install(read, items):
    if not items:
        raise AddGameError(tr('La tarjeta no tiene lista de EZLoader.'))
    return Plan(patches={0: item_image(read, items[0])})


def save_original(data):
    """Keep a copy of the EZLoader item being replaced (once per distinct content)."""
    d = store_dir() / 'ezloader_original'
    d.mkdir(parents=True, exist_ok=True)
    p = d / f'ezloader_{hashlib.sha1(data).hexdigest()[:12]}.bin'
    if not p.exists():
        p.write_bytes(data)
    return p
