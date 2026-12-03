"""Export and import one game's save.

Each item after the loader owns `save_units` x 4 KiB of the 256 KiB SRAM (header byte 0xBA), right after the
saves of the items before it (free gaps keep theirs). The file is that area as it is in the SRAM: SRAM and
FLASH games keep the chip's layout (what emulators use for .sav files); games patched from EEPROM keep the
8-byte blocks with their bytes reversed (the GBATA layout)."""
from .addgame import AddGameError
from .i18n import tr

UNIT = 0x1000


class SaveFileError(AddGameError):
    pass


def save_area(items, index):
    """(offset, size) in bytes of the save of items[index]; size 0 if it has none."""
    if not 1 <= index < len(items):
        raise SaveFileError(tr('Ese elemento no es un juego.'))
    start = sum(it.save_units for it in items[1:index])
    return start * UNIT, items[index].save_units * UNIT


def export_bytes(sram, items, index):
    off, size = save_area(items, index)
    if not size:
        raise SaveFileError(tr('Este juego no tiene partida en la SRAM.'))
    if off + size > len(sram):
        raise SaveFileError(tr('La partida de este juego queda fuera de la SRAM.'))
    return sram[off:off + size]


def fit_import(data, size):
    """The file made to fill the save area: a smaller file is padded with FF (as an empty chip reads); a
    larger one is accepted only if what does not fit is empty (all 00 or all FF, as some emulators pad)."""
    if not size:
        raise SaveFileError(tr('Este juego no tiene partida en la SRAM.'))
    if not data:
        raise SaveFileError(tr('El archivo está vacío.'))
    if len(data) > size:
        rest = data[size:]
        if rest.count(rest[0]) != len(rest) or rest[0] not in (0x00, 0xFF):
            raise SaveFileError(tr('El archivo ({have} bytes) es mayor que la partida de este juego ({size} bytes).',
                                   have=len(data), size=size))
        data = data[:size]
    return bytes(data) + b'\xff' * (size - len(data))


def looks_random(data):
    """True when data reads like noise, as an SRAM does after its battery has run out: next to no 00 or FF
    bytes (real saves and unused space are full of them) and nearly every byte value present."""
    if len(data) < 0x1000:
        return False
    blank = data.count(0x00) + data.count(0xFF)
    return blank * 50 < len(data) and len(set(data)) > 200


def save_state(sram, items, index):
    """'none' (the game has no save area), 'empty' (all FF or all 00), 'random' (noise: likely lost) or
    'data'."""
    off, size = save_area(items, index)
    if not size:
        return 'none'
    data = sram[off:off + size]
    if len(data) < size:
        return 'none'
    if data.count(data[0]) == len(data) and data[0] in (0x00, 0xFF):
        return 'empty'
    return 'random' if looks_random(data) else 'data'


def battery_flat(sram):
    """True when the whole SRAM looks like noise: the cart's battery has most likely run out and saves
    are lost when it is unplugged."""
    return looks_random(sram)
