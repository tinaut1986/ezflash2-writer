"""Dump the visible 32 MB of an EZ-Flash II (page 0) twice, compare, and save it with the item list.
Read-only.

Usage: ez_dump.py out_dir [mib]      dump from the cart
       ez_dump.py --split image.bin  only re-split an existing image (no hardware)
"""
import hashlib
import json
import pathlib
import re
import sys
import time
import zlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

MIB = 1 << 20
BLOCK = 32 * 1024


def items_from_image(a):
    """Walk the EZLoader list in an image (same rules as EZCart.items)."""
    out, off = [], 0
    while off + 256 <= len(a):
        h = a[off:off + 256]
        if h[0xB2] != 0x96:
            break
        size = (h[0xB8] | h[0xB9] << 8) * BLOCK
        title = h[0xA0:0xAC].split(b'\0')[0].decode('ascii', 'replace')
        code = h[0xAC:0xB0].split(b'\0')[0].decode('ascii', 'replace')
        out.append((off, size, title, code, h[0xBE]))
        if h[0xBE] != 0xCE or size == 0:
            break
        off += size
    return out


def split(a, items, out):
    meta = {'size': len(a), 'crc32': f'{zlib.crc32(a):08X}', 'sha1': hashlib.sha1(a).hexdigest(), 'items': []}
    for o, s, t, k, f in items:
        data = a[o:o + s]
        name = re.sub(r'[^A-Za-z0-9 ._-]', '_', f'{o:08X} {t} {k}'.strip()) + '.gba'
        (out / name).write_bytes(data)
        meta['items'].append({'offset': o, 'size': s, 'title': t, 'code': k, 'flag': f, 'file': name,
                              'crc32': f'{zlib.crc32(data):08X}', 'sha1': hashlib.sha1(data).hexdigest()})
    (out / 'contents.json').write_text(json.dumps(meta, indent=2))
    print(json.dumps(meta, indent=2))


def dump(out, size):
    from ezcart import EZCart
    with EZCart() as c:
        if not c.present:
            sys.exit('cart did not answer like an EZ-Flash II; nothing dumped')
        items = c.items()
        passes = []
        for n in (1, 2):
            t = time.time()
            buf = bytearray()
            for off in range(0, size, MIB):
                buf += c.read(off, MIB)
                print(f'\rpass {n}: {len(buf) // MIB}/{size // MIB} MiB', end='', flush=True)
            print(f'  {time.time() - t:.0f} s', flush=True)
            passes.append(bytes(buf))
    a, b = passes
    if a != b:
        bad = sum(1 for i in range(0, size, 64) if a[i:i + 64] != b[i:i + 64])
        first = next(i for i in range(size) if a[i] != b[i])
        sys.exit(f'passes differ: {bad} packets, first at {first:#x}; nothing saved')
    (out / 'ezflash2_page0.bin').write_bytes(a)
    split(a, items, out)


if __name__ == '__main__':
    if sys.argv[1] == '--split':
        img = pathlib.Path(sys.argv[2])
        a = img.read_bytes()
        split(a, items_from_image(a), img.parent)
    else:
        out = pathlib.Path(sys.argv[1])
        out.mkdir(parents=True, exist_ok=True)
        dump(out, (int(sys.argv[2]) if len(sys.argv) > 2 else 32) * MIB)
