"""ROM patches (translations, hacks): IPS, UPS and BPS.

UPS and BPS carry the CRC32 of the ROM they are made for and of the result: a patch for another version of
the game is refused instead of producing a broken ROM. IPS has no such check."""
import zlib

from .addgame import AddGameError
from .i18n import tr


class PatchError(AddGameError):
    pass


def kind(data):
    for magic, name in ((b'PATCH', 'IPS'), (b'UPS1', 'UPS'), (b'BPS1', 'BPS')):
        if data.startswith(magic):
            return name
    return None


def apply(rom, patch):
    k = kind(patch)
    if k == 'IPS':
        return apply_ips(rom, patch)
    if k == 'UPS':
        return apply_ups(rom, patch)
    if k == 'BPS':
        return apply_bps(rom, patch)
    raise PatchError(tr('No es un parche IPS, UPS ni BPS.'))


def _crc(data):
    return zlib.crc32(data) & 0xFFFFFFFF


def _short():
    return PatchError(tr('El parche está cortado o dañado.'))


def apply_ips(rom, patch):
    out = bytearray(rom)
    pos = 5
    while True:
        if pos + 3 > len(patch):
            raise _short()
        if patch[pos:pos + 3] == b'EOF':
            pos += 3
            break
        off = int.from_bytes(patch[pos:pos + 3], 'big')
        size = int.from_bytes(patch[pos + 3:pos + 5], 'big')
        pos += 5
        if size:
            data = patch[pos:pos + size]
            if len(data) != size:
                raise _short()
            pos += size
        else:                               # run of one byte
            if pos + 3 > len(patch):
                raise _short()
            size = int.from_bytes(patch[pos:pos + 2], 'big')
            data = patch[pos + 2:pos + 3] * size
            pos += 3
        if off + size > len(out):
            out.extend(b'\0' * (off + size - len(out)))
        out[off:off + size] = data
    if pos + 3 <= len(patch):               # optional: truncate to this size
        out = out[:int.from_bytes(patch[pos:pos + 3], 'big')]
    return bytes(out)


def _varint(data, pos):
    value, shift = 0, 1
    while True:
        if pos >= len(data):
            raise _short()
        b = data[pos]
        pos += 1
        value += (b & 0x7F) * shift
        if b & 0x80:
            return value, pos
        shift <<= 7
        value += shift


def _footer(rom, patch, out):
    src, dst, own = (int.from_bytes(patch[-12 + 4 * i:-8 + 4 * i or None], 'little') for i in range(3))
    if _crc(patch[:-4]) != own:
        raise PatchError(tr('El parche está dañado (su CRC no coincide).'))
    if _crc(rom) != src:
        raise PatchError(tr('Este parche es para otra versión de la ROM (CRC {want}, esta es {have}).',
                            want=f'{src:08X}', have=f'{_crc(rom):08X}'))
    if _crc(out) != dst:
        raise PatchError(tr('El resultado del parche no es el esperado (CRC distinto).'))


def apply_ups(rom, patch):
    pos = 4
    src_size, pos = _varint(patch, pos)
    dst_size, pos = _varint(patch, pos)
    if len(rom) != src_size:
        raise PatchError(tr('Este parche es para otra versión de la ROM (tamaño {want}, esta tiene {have}).',
                            want=src_size, have=len(rom)))
    out = bytearray(rom[:dst_size].ljust(dst_size, b'\0'))
    at, end = 0, len(patch) - 12
    while pos < end:
        skip, pos = _varint(patch, pos)
        at += skip
        while pos < end:
            x = patch[pos]
            pos += 1
            if x == 0:
                break
            if at < dst_size:
                out[at] ^= x
            at += 1
        at += 1
    _footer(rom, patch, out)
    return bytes(out)


def apply_bps(rom, patch):
    pos = 4
    src_size, pos = _varint(patch, pos)
    dst_size, pos = _varint(patch, pos)
    meta, pos = _varint(patch, pos)
    pos += meta
    if len(rom) != src_size:
        raise PatchError(tr('Este parche es para otra versión de la ROM (tamaño {want}, esta tiene {have}).',
                            want=src_size, have=len(rom)))
    out = bytearray(dst_size)
    o = src_rel = dst_rel = 0
    end = len(patch) - 12
    while pos < end:
        data, pos = _varint(patch, pos)
        cmd, length = data & 3, (data >> 2) + 1
        if o + length > dst_size:
            raise _short()
        if cmd == 0:                        # SourceRead
            out[o:o + length] = rom[o:o + length]
        elif cmd == 1:                      # TargetRead
            out[o:o + length] = patch[pos:pos + length]
            pos += length
        else:
            d, pos = _varint(patch, pos)
            delta = -(d >> 1) if d & 1 else d >> 1
            if cmd == 2:                    # SourceCopy
                src_rel += delta
                out[o:o + length] = rom[src_rel:src_rel + length]
                src_rel += length
            else:                           # TargetCopy (may overlap what it writes)
                dst_rel += delta
                for i in range(length):
                    out[o + i] = out[dst_rel + i]
                dst_rel += length
        o += length
    _footer(rom, patch, out)
    return bytes(out)
