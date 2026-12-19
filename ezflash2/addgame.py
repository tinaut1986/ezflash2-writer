"""Append a game to the end of the EZLoader list.

Order of work, so that a failure never leaves a broken list:
  1. erase the free blocks the game needs and program the game (with its list header fields);
  2. add its menu name in the loader's name table and clear its password entry (only clears bits);
  3. link it: the previous last item's 0xBE goes from 0xCF to 0xCE (clears one bit).
Until step 3 the loader still sees the old list. Every step is read back and verified.
"""
import re
from dataclasses import dataclass

from .cart import BLOCK, MIB, parse_header
from .flash import ERASE, PACKET, Flasher, FlashError, check_bits_only, rewrite_block
from .i18n import tr

CART_BYTES = 32 * MIB
NAME_TABLE = 0xFA00          # loader block 1 at 0x8000 + 0x7A00
NAME_TABLE_END = 0x10000
LOGO_START = bytes.fromhex('24ffae51699aa221')

# save library ID in the ROM -> (EZLoader save type 0xBC, save size in 4 KiB units 0xBA)
SAVE_TYPES = [
    (rb'SRAM_F_V\d\d\d', 'SRAM', 1, 8),
    (rb'SRAM_V\d\d\d', 'SRAM', 1, 8),
    (rb'FLASH1M_V\d\d\d', 'FLASH1M', None, None),
    (rb'FLASH512_V\d\d\d', 'FLASH512', None, None),
    (rb'FLASH_V\d\d\d', 'FLASH', None, None),
    (rb'EEPROM_V\d\d\d', 'EEPROM', None, None),
]


class AddGameError(Exception):
    pass


@dataclass
class PreparedGame:
    image: bytes        # trimmed, padded to 32 KiB, header fields set
    title: str
    code: str
    name: str           # menu name
    save: str           # 'SRAM', 'ninguna', ...
    original_size: int
    patched: bool = False   # FLASH/EEPROM save made to use the cart's SRAM (savepatch.py)


def detect_save(rom):
    for pat, label, typ, size in SAVE_TYPES:
        if re.search(pat, rom):
            return label, typ, size
    return 'ninguna', 0, 0


def prepare(rom, name):
    """Validate a .gba, trim trailing padding like EZClient, make a FLASH/EEPROM save use the cart's SRAM
    (savepatch.py), and set the EZLoader header fields."""
    if len(rom) < 0xC0 or rom[0xB2] != 0x96 or rom[4:12] != LOGO_START:
        raise AddGameError(tr('No parece una ROM de GBA (cabecera no válida).'))
    original_size = len(rom)
    label, typ, ssize = detect_save(rom)
    pad = rom[-1]
    end = len(rom)
    if pad in (0x00, 0xFF):
        end = len(rom.rstrip(bytes([pad])))
    end = max(end, 0xC0)
    patched = typ is None
    if patched:
        from . import savepatch                       # (it imports this module)
        lib = [x for x in savepatch.save_libraries(rom) if x.startswith(label + '_V')]
        rom, end, ssize, typ = savepatch.patch(rom, end, lib[0])
        if end > CART_BYTES:
            raise AddGameError(tr('El juego no cabe en la tarjeta con su parche de partida.'))
    size = (end + BLOCK - 1) // BLOCK * BLOCK
    img = bytearray(rom[:size].ljust(size, b'\xff'))
    img[0xB4] = 0x00
    img[0xB5] = 0xC0
    img[0xB6:0xB8] = b'\0\0'
    img[0xB8:0xBA] = (size // BLOCK).to_bytes(2, 'little')
    img[0xBA:0xBC] = ssize.to_bytes(2, 'little')
    img[0xBC] = typ
    img[0xBD] = (-sum(img[0xA0:0xBD]) - 0x19) & 0xFF
    img[0xBE] = 0xCF
    img[0xBF] = 0x00
    clean = re.sub(r'[^ -~]', '', name).strip()[:30] or img[0xA0:0xAC].split(b'\0')[0].decode('ascii', 'replace')
    return PreparedGame(bytes(img), img[0xA0:0xAC].split(b'\0')[0].decode('ascii', 'replace'),
                        img[0xAC:0xB0].split(b'\0')[0].decode('ascii', 'replace'), clean, label, original_size,
                        patched)


def placed_image(game, save_units_before):
    """The game's image for a place in the list whose save starts after `save_units_before` (4 KiB units):
    a FLASH1M game patched for the cart keeps that position in its code (savepatch.py)."""
    from . import savepatch
    return savepatch.set_base(game.image, save_units_before)


PW_PTR_TABLE = 0x7308        # EZLoader: magic/pointer pairs; +0x10 magic 0xAB3D4562, +0x14 password table
PW_MAGIC = 0xAB3D4562


def password_table(cart):
    """Offset of the EZLoader's per-game password table (8 bytes per game, all 0 = no password).
    Entries left FF make the EZLoader ask for a password when the game is started.
    None when item 0 is the project's own loader, which has no passwords."""
    if cart.read(0xAC, 4) == b'EZL2':
        return None
    t = cart.read(PW_PTR_TABLE, 64)
    magic = int.from_bytes(t[0x10:0x14], 'little')
    ptr = int.from_bytes(t[0x14:0x18], 'little')
    if magic == PW_MAGIC and 0x08000000 <= ptr < 0x08000000 + 0x18000:
        return ptr - 0x08000000
    # Other EZLoader builds keep the magic/pointer pair elsewhere (Clementis's: magic at 0x7220): look for
    # it in the loader, and take it only if there is exactly one.
    loader = cart.read(0, 0x18000)
    m = PW_MAGIC.to_bytes(4, 'little')
    found = set()
    i = loader.find(m)
    while i >= 0:
        ptr = int.from_bytes(loader[i + 4:i + 8], 'little')
        if i % 4 == 0 and 0x08000000 <= ptr < 0x08000000 + 0x18000:
            found.add(ptr - 0x08000000)
        i = loader.find(m, i + 1)
    if len(found) != 1:
        raise AddGameError(tr('No reconozco la tabla de contraseñas de este EZLoader.'))
    return found.pop()


@dataclass
class Plan:
    start: int
    size: int
    erase_blocks: list
    prev: object
    name_off: int
    name_record: bytes
    pw_off: int
    head_block: object = None


SRAM_UNITS = 63              # 256 KiB of battery SRAM in 4 KiB units (the window register wraps after 64);
                             # the last unit holds the own loader's settings (own_loader.SETTINGS_OFFSET)


def check_save_space(used_units, need_units):
    """Saves are kept one after another in the cart's SRAM: a new one must fit after the others, or the
    game's window would wrap round onto the first games' saves."""
    if used_units + need_units > SRAM_UNITS:
        raise AddGameError(tr('No queda sitio para su partida: necesita {need} KB y quedan {free} KB de los 252 KB '
                              'para partidas de la tarjeta.', need=need_units * 4, free=max(0, SRAM_UNITS - used_units) * 4))


def plan(cart, game, items):
    if not items:
        raise AddGameError(tr('La tarjeta no tiene lista de EZLoader.'))
    last = items[-1]
    start = last.offset + last.size
    end = start + len(game.image)
    if end > CART_BYTES:
        raise AddGameError(tr('No cabe: necesita {need} y quedan {free}.', need=f'{len(game.image) / MIB:.2f} MB',
                              free=f'{(CART_BYTES - start) / MIB:.2f} MB'))
    check_save_space(sum(it.save_units for it in items[1:]), game.image[0xBA])
    first_full = (start + ERASE - 1) // ERASE
    head = min(first_full * ERASE, end) - start
    head_block = None
    if head and cart.read(start, head) != b'\xff' * head:
        # the free space shares an erase block with the previous item and holds old data:
        # that block is rewritten keeping everything before `start`, FF after it
        head_block = start // ERASE
    blocks = list(range(first_full, (end + ERASE - 1) // ERASE))
    table = cart.read(NAME_TABLE, NAME_TABLE_END - NAME_TABLE)
    pos = 0
    while pos < len(table) and table[pos] == 0x18:
        pos += 2 + table[pos + 1]
    rec = bytes([0x18, len(game.name)]) + game.name.encode('ascii')
    if pos + len(rec) > len(table) or table[pos:pos + len(rec)] != b'\xff' * len(rec):
        raise AddGameError(tr('No hay sitio libre en la tabla de nombres del EZLoader.'))
    pw = password_table(cart)
    if pw is not None:                                 # the own loader has no passwords
        pw += (len(items) - 1) * 8                     # games are numbered from 0, the loader is not counted
        if cart.read(pw // 64 * 64, 64)[pw % 64:pw % 64 + 8] not in (b'\xff' * 8, b'\0' * 8):
            raise AddGameError(tr('La entrada de contraseña del juego nuevo no está libre.'))
    return Plan(start, len(game.image), blocks, last, NAME_TABLE + pos, rec, pw, head_block)


def touched_blocks(p):
    """Erase blocks an append may change (for the safety snapshot)."""
    tb = {0, p.prev.offset // ERASE, (p.prev.offset + 0xBE) // ERASE}  # block 0 holds the name (password) tables
    if p.head_block is not None:
        tb.add(p.head_block)
    elif p.start % ERASE:
        tb.add(p.start // ERASE)    # free FF space after the previous item, programmed without an erase
    tb.update(p.erase_blocks)
    return sorted(tb)


def _program_bits(f, cart, off, new_bytes):
    """Program a small change (only 1 -> 0) at off, in whole 64-byte packets of unchanged FF words."""
    a = off // PACKET * PACKET
    b = (off + len(new_bytes) + PACKET - 1) // PACKET * PACKET
    f.read_mode()
    cur = cart.read(a, b - a)
    want = bytearray(cur)
    want[off - a:off - a + len(new_bytes)] = new_bytes
    if not check_bits_only(cur, want):
        raise AddGameError(tr('El cambio en {addr} necesitaría borrar; no se hace.', addr=f'0x{off:07X}'))
    # Every halfword of the packet is sent with the value it must end up with (its current value when it
    # does not change). Sending FFFF over cells already at 0 asks the flash to raise bits it cannot raise:
    # it programs the rest, but flags the operation as failed and keeps toggling its status until a reset
    # (seen on hardware 2026-12-01: the open firmware waited out its deadline; the original hung).
    data = bytearray(want)
    # One program command per 64-byte packet, and only for packets that change: a small multi-packet
    # program that does not start on a 32 KiB boundary hung the writer firmware twice (2026-12-01).
    f.write_mode()
    for o in range(0, b - a, PACKET):
        if want[o:o + PACKET] != cur[o:o + PACKET]:
            f.program(a + o, bytes(data[o:o + PACKET]))
    f.read_mode()
    if cart.read(a, b - a) != bytes(want):
        raise FlashError(tr('La verificación falló en {addr}.', addr=f'0x{a:07X}'))


def append(cart, game, items, progress=None):
    """Run the plan. progress(done, total, phase)."""
    p = plan(cart, game, items)
    save_before = sum(it.save_units for it in items[1:])     # where the loader will put this game's save
    image = placed_image(game, save_before)
    units = image[0xBA]
    if units and (save_before + units) * 0x1000 <= cart.SRAM_BYTES:
        # an empty save for the new game: what an earlier game left there would look like a broken save.
        # No game uses that part of the SRAM yet (it is after every listed game's save).
        if progress:
            progress(0, 1, tr('Vaciando la partida del juego nuevo'))
        cart.write_sram(save_before * 0x1000, b'\xff' * (units * 0x1000))
    f = Flasher(cart)
    total = len(p.erase_blocks) * ERASE + p.size * 2
    done = 0
    if p.head_block is not None:
        if progress:
            progress(0, total, tr('Preparando el hueco'))
        base = p.head_block * ERASE
        f.read_mode()
        old = cart.read(base, ERASE)
        keep = p.start - base
        rewrite_block(cart, p.head_block, old[:keep] + b'\xff' * (ERASE - keep), expect_old=old)
    # Each erase and each 32 KiB piece is checked right away: a cart pulled out (or a contact lost) half way
    # is noticed at once, not after the whole game has been sent to nowhere (seen on hardware 2026-12-03).
    for blk in p.erase_blocks:
        f.write_mode()
        f.erase_block(blk)
        f.read_mode()
        if cart.read(blk * ERASE, ERASE) != b'\xff' * ERASE:
            raise FlashError(tr('El bloque {block} no ha quedado vacío tras borrarlo. La lista no se ha tocado.',
                                block=f'0x{blk:X}'))
        done += ERASE
        if progress:
            progress(done, total, tr('Borrando'))
    for o in range(0, p.size, 0x8000):
        piece = image[o:o + 0x8000]
        f.write_mode()
        f.program(p.start + o, piece)
        done += len(piece)
        if progress:
            progress(done, total, tr('Grabando'))
        f.read_mode()
        if cart.read(p.start + o, len(piece)) != piece:
            raise FlashError(tr('El juego grabado no coincide al leerlo (en {addr}). La lista no se ha tocado.',
                                addr=f'0x{p.start + o:07X}'))
        done += len(piece)
        if progress:
            progress(done, total, tr('Grabando y verificando'))
    _program_bits(f, cart, p.name_off, p.name_record)
    if p.pw_off is not None:
        _program_bits(f, cart, p.pw_off, b'\0' * 8)    # no password
    _program_bits(f, cart, p.prev.offset + 0xBE, b'\xce')
    h = cart.read(p.start, 256)
    it = parse_header(p.start, h)
    if it is None or not it.last or cart.read(p.prev.offset + 0xBE, 64)[0] != 0xCE:
        raise FlashError(tr('El enlace en la lista no se ha verificado.'))
    return p
