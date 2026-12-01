"""Full-cart backup: read twice, compare, save the image, split the loader items, write a manifest."""
import datetime
import hashlib
import json
import pathlib
import re
import zlib

from .cart import EZCart, items_from_image, MIB


class BackupError(Exception):
    pass


def describe_diff(a, b, base=0):
    """Spanish summary of where two equal-length reads differ: count and the first ranges."""
    ranges = []
    for i in range(0, len(a), 64):
        if a[i:i + 64] != b[i:i + 64]:
            if ranges and ranges[-1][1] == i:
                ranges[-1][1] = i + 64
            else:
                ranges.append([i, i + 64])
    n = sum((e - s) // 64 for s, e in ranges)
    shown = ', '.join(f'0x{base + s:07X}-0x{base + e - 1:07X}' for s, e in ranges[:4])
    more = f' y {len(ranges) - 4} zonas más' if len(ranges) > 4 else ''
    return f'({n} bloques de 64 bytes en {len(ranges)} zona(s): {shown}{more})'


def backup(out_dir, size=32 * MIB, progress=None, cancelled=lambda: False, cart=None):
    """Back up `size` bytes of the cart into a new timestamped folder under out_dir.

    progress(done_bytes, total_bytes, phase) is called as data comes in. Returns the folder path.
    """
    total = size * 2
    passes = []
    own = cart is None
    c = cart or EZCart()
    if own:
        c.present = c.open()
    try:
        if not c.present:
            raise BackupError('La tarjeta no responde como una EZ-Flash II.')
        for n in (1, 2):
            buf = bytearray()
            for off in range(0, size, MIB):
                if cancelled():
                    raise BackupError('Cancelado.')
                buf += c.read(off, MIB)
                if progress:
                    progress((n - 1) * size + len(buf), total, f'Lectura {n} de 2')
            passes.append(bytes(buf))
    finally:
        if own:
            c.close()
    a, b = passes
    if a != b:
        raise BackupError('Las dos lecturas no coinciden ' + describe_diff(a, b) +
                          '. No se ha guardado nada.\n\nSi se repite, limpia los contactos de la tarjeta '
                          'con alcohol isopropílico y vuelve a intentarlo.')
    stamp = datetime.datetime.now().strftime('%Y-%m-%d_%H%M%S')
    out = pathlib.Path(out_dir) / f'ezflash2-backup-{stamp}'
    out.mkdir(parents=True, exist_ok=False)
    (out / 'cart.bin').write_bytes(a)
    write_items(a, out)
    return out


def export_items(items, out_dir, progress=None, cancelled=lambda: False, cart=None):
    """Read the given loader items from the cart (twice, compared) and save each as .gba."""
    total = sum(it.size for it in items) * 2
    done = 0
    saved = []
    own = cart is None
    c = cart or EZCart()
    if own:
        c.present = c.open()
    try:
        for it in items:
            reads = []
            for n in (1, 2):
                buf = bytearray()
                for off in range(it.offset, it.offset + it.size, MIB):
                    if cancelled():
                        raise BackupError('Cancelado.')
                    chunk = c.read(off, min(MIB, it.offset + it.size - off))
                    buf += chunk
                    done += len(chunk)
                    if progress:
                        progress(done, total, f'{it.title} ({n}/2)')
                reads.append(bytes(buf))
            if reads[0] != reads[1]:
                raise BackupError(f'«{it.title}» no se ha leído igual las dos veces '
                                  + describe_diff(reads[0], reads[1], it.offset)
                                  + '.\n\nLimpia los contactos de la tarjeta y vuelve a intentarlo.')
            name = re.sub(r'[^A-Za-z0-9 ._-]', '_', f'{it.title} {it.code}'.strip()) + '.gba'
            path = pathlib.Path(out_dir) / name
            path.write_bytes(reads[0])
            saved.append(path)
    finally:
        if own:
            c.close()
    return saved


def write_items(image, out):
    """Write each loader item as .gba plus contents.json (hashes of image and items)."""
    meta = {'size': len(image), 'crc32': f'{zlib.crc32(image):08X}', 'sha1': hashlib.sha1(image).hexdigest(),
            'items': []}
    for it in items_from_image(image):
        data = image[it.offset:it.offset + it.size]
        name = re.sub(r'[^A-Za-z0-9 ._-]', '_', f'{it.offset:08X} {it.title} {it.code}'.strip()) + '.gba'
        (out / name).write_bytes(data)
        meta['items'].append({'offset': it.offset, 'size': it.size, 'title': it.title, 'code': it.code,
                              'last': it.last, 'file': name, 'crc32': f'{zlib.crc32(data):08X}',
                              'sha1': hashlib.sha1(data).hexdigest()})
    (out / 'contents.json').write_text(json.dumps(meta, indent=2))
    return meta
