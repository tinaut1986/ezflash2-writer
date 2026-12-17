"""Original (retail) GBA cartridges in the writer: recognise one without writing to it, find the ROM size and
the save type, read the ROM, read and write the save.

An original cart is recognised from its header alone (Nintendo logo, header checksum, a retail game code and
maker code, the game code in the No-Intro list when it is cached), before anything is written: the EZ-Flash
detection writes to registers at 0x09FE0000 and 0x09C40000-0x09E20000, which on a cart of up to 16 MB fall in
the EEPROM's address range. A header that does not pass gets that detection (a few loose writes, no erase or
program: harmless to an EEPROM, which needs 73 or 81 bits in a row to store anything) and, if no EZ-Flash
answers, is taken for an original after all.

Saves live on the /CS2 bus (SRAM and FLASH, 0x0E000000) or in a serial EEPROM; which one a game uses comes
from the library name in its ROM (SRAM_Vnnn, FLASH_Vnnn, FLASH512_Vnnn, FLASH1M_Vnnn, EEPROM_Vnnn)."""
import re
import time

from .addgame import AddGameError
from .cart import HEADER_LOGO, parse_header
from .i18n import tr
from . import own_loader

MB = 0x100000
MAX_ROM = 32 * MB
SAVE_SIZES = {'SRAM': 0x8000, 'FLASH': 0x10000, 'FLASH512': 0x10000, 'FLASH1M': 0x20000}
LIB = re.compile(rb'(SRAM_F|SRAM|FLASH1M|FLASH512|FLASH|EEPROM)_V\d{3}')


class OriginalError(AddGameError):
    pass


RETAIL_CODE = re.compile(rb'[A-Z0-9]{4}')     # game code at 0xAC, e.g. AXVE
RETAIL_MAKER = re.compile(rb'[A-Z0-9]{2}')    # maker code at 0xB0, e.g. 01


def looks_retail(h, known_codes=None):
    """True if a valid header (logo and checksum already checked) has what every retail game has: a game
    code of 4 capitals or digits and a maker code of 2, and, when the No-Intro list is at hand
    (known_codes, see gamedb.known_codes), a game code that the list knows. A flash cart's loader fails
    this whatever it is called (the EZLoader has no game code), so the EZ-Flash detection gets to run."""
    code = bytes(h[0xAC:0xB0])
    if not RETAIL_CODE.fullmatch(code) or not RETAIL_MAKER.fullmatch(bytes(h[0xB0:0xB2])):
        return False
    return known_codes is None or code.decode('ascii') in known_codes


def identify(w, strict=True, known_codes=None):
    """Header info of an original cart, or None (an EZ-Flash, no cart, or a header that does not read
    right). Only reads. The writer must be in a session (command 05).

    strict (before the EZ-Flash detection, which writes): the header must also look like a retail game's
    (looks_retail). Not strict (after that detection found no EZ-Flash): any valid header that is not an
    EZ-Flash loader, so an unusual original still reads as one."""
    h = w.read(0, 0x100)
    if h != w.read(0, 0x100) or h[4:4 + len(HEADER_LOGO)] != HEADER_LOGO:
        return None
    it = parse_header(0, h)
    if it is None or not it.header_ok:
        return None
    if it.title.upper().startswith('EZLOADER') or own_loader.is_own(it):
        return None
    if strict:
        if known_codes is None:
            from .gamedb import known_codes as cached
            known_codes = cached()
        if not looks_retail(h, known_codes):
            return None
    return {'title': it.title, 'code': it.code, 'maker': h[0xB0:0xB2].decode('ascii', 'replace'),
            'version': h[0xBC], 'complement': h[0xBD]}


def _beyond_end(w, off, size):
    """True if what reads at `off` (past a candidate ROM size) does not look like ROM: unstable, open bus
    (the address comes back), a mirror of `off - size`, or at most two different byte values in 4 KiB (past
    the end some carts read all zeros, others the same halfword over and over)."""
    a = w.read(off, 0x1000)
    if a != w.read(off, 0x1000):
        return True
    if all(a[i] | a[i + 1] << 8 == ((off + i) // 2) & 0xFFFF for i in range(0, 64, 2)):
        return True
    if len(set(a)) <= 2:
        return True
    return a == w.read(off - size, 0x1000)


def rom_size(w):
    """Smallest power of two from 1 MB on past which nothing reads like ROM (8 spots spread over the next
    stretch of the same size)."""
    size = MB
    while size < MAX_ROM:
        spots = [size + k * size // 8 for k in range(8)]
        if all(_beyond_end(w, s, size) for s in spots):
            return size
        size *= 2
    return MAX_ROM


def save_type(rom):
    """('SRAM' | 'FLASH' | 'FLASH512' | 'FLASH1M' | 'EEPROM' | None, library name or None)."""
    m = LIB.search(rom)
    if not m:
        return None, None
    label = m.group(1).decode()
    return ('SRAM' if label == 'SRAM_F' else label), m.group().decode()


def find_save_type(w, size, progress=None):
    """Read the ROM 1 MB at a time until the save library name shows up (most games have it early)."""
    tail = b''
    for off in range(0, size, MB):
        chunk = w.read(off, MB)
        label, lib = save_type(tail + chunk)
        if progress:
            progress(off + MB, size)
        if label:
            return label, lib
        tail = chunk[-32:]
    return None, None


def read_rom(w, size, progress=None, cancelled=None):
    """The ROM read twice, 1 MB at a time, each piece compared."""
    out = bytearray()
    for off in range(0, size, MB):
        if cancelled and cancelled():
            raise OriginalError(tr('Cancelado.'))
        a = w.read(off, MB)
        if a != w.read(off, MB):
            raise OriginalError(tr('La ROM no se lee igual dos veces en {addr}. Limpia los contactos del cartucho '
                                   'y de la ranura y vuelve a intentarlo.', addr=f'0x{off:07X}'))
        out += a
        if progress:
            progress(off + MB, size)
    return bytes(out)


# --- the /CS2 bus: SRAM and FLASH --------------------------------------------------------------

def _cs2_read(w, addr, n):
    if w.open_fw:
        return w.read_sram_counted(addr, n)
    w.cmd([0x03, addr & 0xFF, addr >> 8])
    return bytes(w.dev.read(0x82, n, timeout=20000))


def _cs2_byte(w, addr, value):
    w.cmd([0x20, addr & 0xFF, addr >> 8, value], settle=0)


def _flash_bank(w, bank):
    for a, v in ((0x5555, 0xAA), (0x2AAA, 0x55), (0x5555, 0xB0), (0x0000, bank)):
        _cs2_byte(w, a, v)


def read_save(w, label, progress=None):
    """The save, read twice and compared. EEPROM: 512 bytes or 8 KiB as detected (512 if it cannot tell,
    which only happens when the whole EEPROM holds the same byte)."""
    if label == 'EEPROM':
        return read_eeprom(w, eeprom_size(w) or 0x200, progress)
    if label not in SAVE_SIZES:
        raise OriginalError(tr('Este juego no guarda partidas.'))
    size = SAVE_SIZES[label]
    out = []
    for _ in range(2):
        data = b''
        for bank in range(size // 0x10000 or 1):
            if label == 'FLASH1M':
                _flash_bank(w, bank)
            data += _cs2_read(w, 0, min(size, 0x10000))
        if label == 'FLASH1M':
            _flash_bank(w, 0)
        out.append(data)
    if out[0] != out[1]:
        raise OriginalError(tr('La partida no se lee igual dos veces. Limpia los contactos y vuelve a intentarlo.'))
    return out[0]


def write_sram(w, data):
    """Write an SRAM save (32 KiB pieces from address 0) and check it by reading it back."""
    for o in range(0, len(data), 0x8000):
        piece = data[o:o + 0x8000]
        w.cmd([0x04, o & 0xFF, o >> 8])
        w.dev.write(0x02, piece, timeout=20000)
        time.sleep(0.02)            # let the writer store the last packets before the next command
        if _cs2_read(w, o, len(piece)) != piece:
            raise OriginalError(tr('La partida escrita no coincide al leerla en {addr}.', addr=f'0x{o:05X}'))


def fit_save(data, label, size=None):
    """The file as a save of this type (and size): smaller is padded with FF; larger only if the rest is
    empty (all 00 or all FF, as some emulators pad)."""
    size = size or SAVE_SIZES[label]
    if not data:
        raise OriginalError(tr('El archivo está vacío.'))
    if len(data) > size:
        rest = data[size:]
        if rest.count(rest[0]) != len(rest) or rest[0] not in (0x00, 0xFF):
            raise OriginalError(tr('El archivo ({have} bytes) es mayor que la partida de este juego ({size} bytes).',
                                   have=len(data), size=size))
        data = data[:size]
    return bytes(data) + b'\xff' * (size - len(data))


# --- serial EEPROM (firmware command 0x34) -------------------------------------------------------

EE_ADDR = [0x34, 0x80, 0xFF, 0xFF]  # halfword 0xFFFF80: the EEPROM range for carts of up to 16 and of 32 MB


def _ee_xfer(w, bits, nin):
    """Send `bits` (0/1, one per write cycle on D0) and read `nin` bits, /CS low the whole time."""
    from .usbdev import EP_REPLY
    if not getattr(w, 'eeprom_ok', False):
        version = tuple(int(x) for x in w.status()['version'].split('.')) if w.open_fw else (0,)
        if version < (1, 3):
            raise OriginalError(tr('Las partidas EEPROM necesitan el firmware abierto 1.3 o posterior en el '
                                   'grabador (Ajustes > Avanzado). Desenchufa y vuelve a enchufar el grabador '
                                   'con la app abierta para cargarlo.'))
        w.eeprom_ok = True
    packed = bytearray((len(bits) + 7) // 8)
    for i, b in enumerate(bits):
        if b:
            packed[i >> 3] |= 0x80 >> (i & 7)
    w.cmd(EE_ADDR + [len(bits), nin] + list(packed), settle=0)
    r = bytes(w.dev.read(EP_REPLY, 64, timeout=1000))
    if r[:2] != b'EE' or r[2] != nin:
        raise OriginalError(tr('El grabador no ha entendido la orden de EEPROM; actualiza su firmware.'))
    return [r[3 + (i >> 3)] >> (7 - (i & 7)) & 1 for i in range(nin)]


def _bits(value, n):
    return [value >> (n - 1 - k) & 1 for k in range(n)]


def _ee_request(w, block, abits, cmd, data=b''):
    bits = list(cmd) + _bits(block, abits)
    for byte in data:
        bits += _bits(byte, 8)
    _ee_xfer(w, bits + [0], 0)


def eeprom_read_block(w, block, abits):
    """8 bytes of EEPROM block `block`; abits = 6 (512 bytes) or 14 (8 KiB). The request and the answer go
    in two commands: like the GBA's two DMAs, /CS has to go high before the EEPROM answers."""
    _ee_request(w, block, abits, (1, 1))
    got = _ee_xfer(w, [], 68)[4:]
    return bytes(sum(got[8 * k + j] << (7 - j) for j in range(8)) for k in range(8))


def eeprom_write_block(w, block, abits, data):
    """Write 8 bytes to block `block` and wait until the EEPROM is ready again (bit 0 reads 1)."""
    _ee_request(w, block, abits, (1, 0), data)
    end = time.monotonic() + 0.1
    while time.monotonic() < end:
        if _ee_xfer(w, [], 1)[0]:
            return
    raise OriginalError(tr('La EEPROM no ha terminado de escribir el bloque {n}.', n=block))


def eeprom_size(w):
    """512 or 8192 bytes, or None when the contents are too uniform to tell (that needs a write).

    A 512-byte EEPROM takes only the first 6 address bits of a 14-bit request: for small block numbers
    those are 0, so every 14-bit read returns block 0. An 8 KiB EEPROM gives different blocks."""
    wide = {eeprom_read_block(w, b, 14) for b in (0, 1, 2, 3, 5, 9, 17, 33, 100, 200)}   # all < 256
    if len(wide) > 1:
        return 0x2000
    narrow = {eeprom_read_block(w, b, 6) for b in (0, 1, 2, 3, 5, 9, 17, 33)}
    if len(narrow) > 1:
        return 0x200
    return None


def read_eeprom(w, size, progress=None):
    """The whole EEPROM, read twice and compared, as emulators keep it (bits in the order they come out)."""
    abits = 6 if size == 0x200 else 14
    out = []
    for n in range(2):
        data = bytearray()
        for b in range(size // 8):
            data += eeprom_read_block(w, b, abits)
            if progress:
                progress(n * size + len(data), 2 * size)
        out.append(bytes(data))
    if out[0] != out[1]:
        raise OriginalError(tr('La partida no se lee igual dos veces. Limpia los contactos y vuelve a intentarlo.'))
    return out[0]


def write_eeprom(w, data, progress=None):
    """Write the blocks that differ, then read everything back."""
    size = len(data)
    abits = 6 if size == 0x200 else 14
    for b in range(size // 8):
        want = data[8 * b:8 * b + 8]
        if eeprom_read_block(w, b, abits) != want:
            eeprom_write_block(w, b, abits, want)
        if progress:
            progress(b + 1, size // 8)
    for b in range(size // 8):
        if eeprom_read_block(w, b, abits) != data[8 * b:8 * b + 8]:
            raise OriginalError(tr('La partida escrita no coincide al leerla en {addr}.', addr=f'0x{8 * b:04X}'))


def eeprom_size_for_import(w):
    """Like eeprom_size(); when the contents cannot tell (all the same byte), find out by writing block 1
    with 6-bit addressing and reading it back. Only used right before the whole EEPROM is written."""
    size = eeprom_size(w)
    if size:
        return size
    probe = bytes([0x5A, 0xA5, 0x3C, 0xC3, 0x0F, 0xF0, 0x69, 0x96])
    eeprom_write_block(w, 1, 6, probe)
    return 0x200 if eeprom_read_block(w, 1, 6) == probe else 0x2000


# --- FLASH save chips (firmware command 0x35) ----------------------------------------------------

FLASH_MAKERS = {0x32: 'Panasonic', 0xBF: 'SST', 0xC2: 'Macronix', 0x62: 'Sanyo', 0x1F: 'Atmel'}


def _flash_cmd(w, value):
    for a, v in ((0x5555, 0xAA), (0x2AAA, 0x55), (0x5555, value)):
        _cs2_byte(w, a, v)


def flash_id(w):
    """(maker, device) of the FLASH chip, from its ID mode."""
    _flash_cmd(w, 0x90)
    time.sleep(0.02)
    ident = _cs2_read(w, 0, 64)[:2]
    _flash_cmd(w, 0xF0)
    _cs2_byte(w, 0, 0xF0)
    time.sleep(0.02)
    return ident[0], ident[1]


def write_flash(w, data, label, progress=None):
    """Erase the FLASH chip and program `data` (64 or 128 KiB), then read it all back."""
    version = tuple(int(x) for x in w.status()['version'].split('.')) if w.open_fw else (0,)
    if version < (1, 4):
        raise OriginalError(tr('Escribir partidas FLASH necesita el firmware abierto 1.4 o posterior en el '
                               'grabador. Desenchufa y vuelve a enchufar el grabador con la app abierta para '
                               'cargarlo.'))
    maker, device = flash_id(w)
    if maker not in FLASH_MAKERS:
        raise OriginalError(tr('El chip FLASH de la partida no responde ({id}). Limpia los contactos y vuelve '
                               'a intentarlo.', id=f'{maker:02X}{device:02X}'))
    if maker == 0x1F:
        raise OriginalError(tr('Este cartucho lleva un chip FLASH Atmel, que se escribe de otra forma; todavía '
                               'no está hecho.'))
    tell = progress or (lambda *_: None)
    tell(0, len(data), tr('Borrando la partida'))
    _flash_cmd(w, 0x80)
    _flash_cmd(w, 0x10)                 # chip erase (both banks of a 128 KiB chip)
    end = time.monotonic() + 10
    while _cs2_read(w, 0, 64) != b'\xff' * 64:
        if time.monotonic() > end:
            raise OriginalError(tr('El chip FLASH no ha terminado de borrarse.'))
        time.sleep(0.05)
    for bank in range(len(data) // 0x10000 or 1):
        if label == 'FLASH1M':
            _flash_bank(w, bank)
        piece = data[bank * 0x10000:(bank + 1) * 0x10000]
        w.cmd([0x35, 0, 0], settle=0)
        for o in range(0, len(piece), 0x1000):  # one command, data in 4 KiB writes for the progress
            w.dev.write(0x02, piece[o:o + 0x1000], timeout=20000)
            tell(bank * 0x10000 + o + 0x1000, len(data), tr('Escribiendo la partida'))
        time.sleep(0.1)                 # the last packets are programmed before the next command
        failed = w.status()['flash_fail']
        if failed:
            raise OriginalError(tr('{n} bytes de la partida no se han podido programar.', n=failed))
    if label == 'FLASH1M':
        _flash_bank(w, 0)
