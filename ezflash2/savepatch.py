"""Games that save with FLASH or EEPROM, made to save in the EZ-Flash II battery SRAM (issue #2).

`patch` finds the routines of Nintendo's save library in the ROM and points them at the project's own
routines (loader/save_patch.s, built into save_patch.bin), placed after the game's data:
  - FLASH (FLASH_V12x, FLASH512_V13x, FLASH1M_V10x): the function that reads the chip ID returns a fixed ID
    (it sends commands to 0x0E005555, which on SRAM would overwrite the save), every entry of the library's
    chip table gets our program / erase chip / erase sector routines, and the FLASH1M bank switch jumps to
    ours. Reading needs no change: the library reads 0x0E000000 byte by byte, where the SRAM is.
  - EEPROM (EEPROM_V120-V126): the read and program routines of one 8-byte block jump to ours.
The routines are found by structure (the chip table's layout, the ID command 0x90, the bank switch) and,
for EEPROM, by the byte sequences other open patchers use too. Games already patched (GBATA-style EEPROM or
FLASH patches, EZClient's FLASH1M patch, or ours) are kept as they are.

Save position in the code: a FLASH1M game (128 KiB save) sees two 64 KiB banks. On the EZ-Flash II, the patch EZClient applied replaces
the bank switch with a write of the cart's SRAM window register (0x09C00000, in 4 KiB units). The value is
the game's save offset fixed into the code, as Thumb `lsls rN, rN, #4 ; adds rN, #base` (bank * 16 + base),
right after loading 0x09C00000 (seen in Pokemon Leaf Green as EZClient left it: base 8 = 32 KiB, after
FF6's save). So when the app moves such a game's save in SRAM, `base` has to move with it, or the game
would read and write another game's save.
"""
import pathlib
import re
import struct

from .addgame import AddGameError
from .i18n import tr

BLOB = pathlib.Path(__file__).resolve().parent / 'save_patch.bin'
MAGIC = b'EZ2SAVE1'

SRAM_WINDOW = 0x09C00000


class SavePatchError(AddGameError):
    pass


def base_sites(rom):
    """Offsets (in rom) of the `adds rN, #base` instructions that set the save base, or [] for none."""
    sites = []
    lit = struct.pack('<I', SRAM_WINDOW)
    pos = rom.find(lit)
    while pos >= 0:
        if pos % 4 == 0:
            # Thumb `ldr rX, [pc, #k*4]` (0x48xx-0x4Fxx) whose literal is this word, up to 1 KiB before it
            for a in range(max(0, pos - 1024) & ~1, pos, 2):
                h = rom[a] | rom[a + 1] << 8
                if h & 0xF800 == 0x4800 and ((a + 4) & ~3) + (h & 0xFF) * 4 == pos:
                    sites += _base_after(rom, a + 2)
        pos = rom.find(lit, pos + 1)
    return sorted(set(sites))


def _base_after(rom, a):
    """`lsls rN, rN, #4` then `adds rN, #imm` within the 4 instructions after the load."""
    for b in range(a, min(a + 8, len(rom) - 4), 2):
        h1 = rom[b] | rom[b + 1] << 8
        h2 = rom[b + 2] | rom[b + 3] << 8
        n = h1 & 7
        if h1 & 0xFFC0 == 0x0100 and (h1 >> 3) & 7 == n and h2 & 0xFF00 == 0x3000 | n << 8:
            return [b + 2]
    return []


def save_base(rom):
    """The save base (4 KiB units) the game's code uses, or None if it has no such patch."""
    vals = {rom[s] for s in base_sites(rom)}
    if not vals:
        return None
    if len(vals) != 1:
        raise SavePatchError(tr('El parche de partida de este juego tiene posiciones distintas ({vals}).',
                                vals=sorted(vals)))
    return vals.pop()


def move_save(img, offset, size, old_units, new_units):
    """In img (bytearray), the game at [offset, offset+size) gets its save moved from old_units to new_units:
    rewrite the base in its code. Nothing to do for games without the patch."""
    rom = bytes(img[offset:offset + size])
    sites = base_sites(rom)
    if not sites:
        return 0
    base = save_base(rom)
    if base != old_units:
        raise SavePatchError(tr('El juego en {addr} tiene su partida fijada en {have} KB y la lista dice {want} KB; '
                                'no se mueve.', addr=f'0x{offset:07X}', have=base * 4, want=old_units * 4))
    if not 0 <= new_units <= 0xFF:
        raise SavePatchError('save base out of range')
    for s in sites:
        img[offset + s] = new_units
    return len(sites)


def set_base(rom, units):
    """A copy of rom (a game image) with its FLASH1M save position set to `units` (no change without one)."""
    sites = base_sites(rom)
    if not sites:
        return rom
    if not 0 <= units <= 0xFF:
        raise SavePatchError('save base out of range')
    img = bytearray(rom)
    for s in sites:
        img[s] = units
    return bytes(img)


# --- finding the save library's routines ---------------------------------------------------------------
LIB_ID = re.compile(rb'(FLASH1M_V\d\d\d|FLASH512_V\d\d\d|FLASH_V\d\d\d|EEPROM_V\d\d\d)')
# EEPROM: ReadEepromDword starts with a push, then these bytes (`..` = any byte); ProgramEepromDword starts
# with these bytes (its push included). The same byte sequences are used by other open patchers.
EE_READ = ['a2b0 0d1c 0004 030c 0348 0068 8088 8342 05d3 0148 .. e0']
EE_WRITE = ['30b5 a9b0 0d1c 0004 040c 0348 0068 8088 8442 05d3 0148 .. e0',      # V120-V122
            'f0b5 acb0 0d1c 0004 010c 1206 170e 0348 0068 8088 8142 05d3',          # V124
            'f0b5 4746 80b4 acb0 0e1c 0004 050c 1206 120e 9046 0348 0068']          # V126 (not tried)
# already patched for SRAM by GBATA-style tools: EEPROM read/write, FLASH chip ID forced to 0x1B32
DONE_EE = '0004 0a1c 400b e021 0905 4118'
DONE_FLASH = '1b23 1b02 3220 0343'
DONE_REPRO_1M = '054b 8021 0902 0922 1206 9f44'   # FLASH1M patched for other carts (bank at 0x09000000)
# FLASH1M SwitchFlashBank(u8 bank): AA/55/B0 commands, then the bank number to 0x0E000000
BANK_SWITCH = '0006 000e 054b aa21 1970 054a 5521 1170 b021 1970 e021 0905 0870 7047'
ID_PREFERENCE = [0x1B32, 0x1CC2, 0xD4BF, 0x09C2, 0x1362, 0x3D1F]


def _pat(h):
    parts = h.replace(' ', '').split('..')
    return re.compile(b'.'.join(re.escape(bytes.fromhex(p)) for p in parts), re.S)


def _find(rom, h):
    return [m.start() for m in _pat(h).finditer(rom)]


def _h(rom, a):
    return rom[a] | rom[a + 1] << 8


def flash_chips(rom):
    """The library's chip table entries: (offset, chip id, 128 KiB?) for each."""
    out = []
    for s in range(0, len(rom) - 0x2C, 4):
        if rom[s + 3] != 0x08:
            continue
        p = struct.unpack_from('<5I', rom, s)
        if not all(x >> 24 == 8 for x in p) or not all(x & 1 for x in p[:4]):
            continue
        size, sect = struct.unpack_from('<2I', rom, s + 0x14)
        shift = struct.unpack_from('<H', rom, s + 0x1C)[0]
        if size in (0x10000, 0x20000) and sect == 0x1000 and shift == 12:
            out.append((s, struct.unpack_from('<H', rom, s + 0x28)[0], size == 0x20000))
    return out


def flash_id_function(rom):
    """Start of the function that reads the chip ID: it stores 0x90 to an address loaded as 0x0E005555."""
    res = set()
    lit = struct.pack('<I', 0x0E005555)
    pos = rom.find(lit)
    while pos >= 0:
        if pos % 4 == 0:
            for a in range(max(0, pos - 1024), pos, 2):
                x = _h(rom, a)
                if x & 0xF800 != 0x4800 or ((a + 4) & ~3) + (x & 0xFF) * 4 != pos:
                    continue
                r = (x >> 8) & 7
                for b in range(a, a + 48, 2):
                    y = _h(rom, b)
                    if y & 0xF8FF != 0x2090:                       # movs rY, #0x90
                        continue
                    ry = (y >> 8) & 7
                    if any(_h(rom, c) & 0xFFC0 == 0x7000 and _h(rom, c) & 7 == ry and (_h(rom, c) >> 3) & 7 == r
                           for c in range(b + 2, b + 8, 2)):        # strb rY, [r]
                        for f in range(b, b - 0x80, -2):            # back to its push {..., lr}
                            if _h(rom, f) & 0xFF00 == 0xB500:
                                res.add(f)
                                break
        pos = rom.find(lit, pos + 1)
    return sorted(res)


def save_libraries(rom):
    """Save library IDs named in the ROM ('FLASH1M_V103', ...)."""
    return sorted({x.decode() for x in LIB_ID.findall(rom)})


# --- patching ------------------------------------------------------------------------------------------
def _jump(img, at, target):
    """Thumb jump at `at` to the Thumb code at ROM address `target`: ldr r3, [pc, #k]; bx r3; .word target|1."""
    lit = (at + 4 + 3) & ~3
    img[at:at + 2] = (0x4B00 | (lit - ((at + 4) & ~3)) // 4).to_bytes(2, 'little')
    img[at + 2:at + 4] = (0x4718).to_bytes(2, 'little')                         # bx r3
    if lit != at + 4:
        img[at + 4:at + 6] = (0x46C0).to_bytes(2, 'little')                     # nop
    img[lit:lit + 4] = struct.pack('<I', target | 1)


def patch(rom, end, library):
    """Make a FLASH/EEPROM game save in SRAM. rom: the game, end: end of its data, library: its save library
    ID. Returns (image, end, save_units, save_type): the patched routines' first bytes are changed and our
    routines are placed after `end` (at least 256 bytes after it)."""
    lib1m = library.startswith('FLASH1M')
    if _find(rom, MAGIC.hex()) or (lib1m and base_sites(rom)):
        units = 32 if lib1m else (2 if library.startswith('EEPROM') else 16)
        return rom, end, units, 3 if lib1m else 1                         # already patched (ours / EZClient)
    if library.startswith('EEPROM'):
        if len(_find(rom, DONE_EE)) >= 2:
            return rom, end, 2, 1
        return _patch_eeprom(rom, end, library)
    if _find(rom, DONE_REPRO_1M):
        raise SavePatchError(tr('Este juego ya viene parcheado para otro tipo de cartucho; usa la ROM original.'))
    if not lib1m and _find(rom, DONE_FLASH):
        return rom, end, 16, 1
    return _patch_flash(rom, end, library)


def _append_blob(rom, end):
    blob = BLOB.read_bytes()
    at = (end + 0x1FF) // 0x100 * 0x100
    img = bytearray(rom[:at].ljust(at, b'\xff'))
    img[at:at + len(blob)] = blob
    offs = struct.unpack_from('<8H', blob, 8)
    names = ('program', 'erase_chip', 'erase_sector', 'bank', 'ee_read', 'ee_write', 'mode', 'bank_base')
    return img, at + len(blob), {n: at + o for n, o in zip(names, offs)}


def _unsupported(library, what):
    return SavePatchError(tr('No sé parchear la partida de este juego ({lib}: {what}).', lib=library, what=what))


def _patch_eeprom(rom, end, library):
    reads = [m - 2 for h in EE_READ for m in _find(rom, h)]
    writes = [m for h in EE_WRITE for m in _find(rom, h)]
    if len(reads) != 1 or len(writes) != 1:
        raise _unsupported(library, f'{len(reads)} lectura(s), {len(writes)} escritura(s)')
    if _h(rom, reads[0]) & 0xFF00 != 0xB500 or _h(rom, writes[0]) & 0xFF00 != 0xB500:
        raise _unsupported(library, 'inicio de rutina')
    img, new_end, e = _append_blob(rom, end)
    _jump(img, reads[0], 0x08000000 + e['ee_read'])
    _jump(img, writes[0], 0x08000000 + e['ee_write'])
    return bytes(img), new_end, 2, 1


def _patch_flash(rom, end, library):
    big = library.startswith('FLASH1M')
    chips = flash_chips(rom)
    ids = flash_id_function(rom)
    banks = _find(rom, BANK_SWITCH)
    if not chips or any(c[2] != big for c in chips) or len(ids) != 1 or len(banks) > 1 or (big and not banks):
        raise _unsupported(library, f'{len(chips)} chip(s), {len(ids)} ID, {len(banks)} banco(s)')
    chip_id = next((i for i in ID_PREFERENCE if i in {c[1] for c in chips}), None)
    if chip_id is None:
        raise _unsupported(library, 'ID')
    img, new_end, e = _append_blob(rom, end)
    struct.pack_into('<I', img, e['mode'], 1 if big else 0)
    f = ids[0]                          # chip ID: movs r0, #hi; lsls r0, r0, #8; adds r0, #lo; bx lr
    img[f:f + 8] = struct.pack('<4H', 0x2000 | chip_id >> 8, 0x0200, 0x3000 | chip_id & 0xFF, 0x4770)
    for s, _, _ in chips:
        struct.pack_into('<3I', img, s, 0x08000001 + e['program'], 0x08000001 + e['erase_chip'],
                         0x08000001 + e['erase_sector'])
    for b in banks:
        _jump(img, b, 0x08000000 + e['bank'])
    return bytes(img), new_end, 32 if big else 16, 3 if big else 1
