"""Build a small test cart image for looking at the own loader in an emulator (mGBA): the loader as item 0,
then a list of made-up 32 KiB "games" (copies of the loader's header) with menu names, saves and one free gap.

Usage: python tools/loader_preview.py out.gba [games]
"""
import pathlib
import sys
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from ezflash2 import gaps, own_loader  # noqa: E402
from ezflash2.addgame import NAME_TABLE  # noqa: E402
from ezflash2.cart import BLOCK  # noqa: E402

NAMES = ['Final Fantasy VI Advance', 'Pokemon Verde Hoja', '(libre)', 'The Legend of Zelda: The Minish Cap',
         'Advance Wars', 'Golden Sun', 'Metroid Fusion', 'Castlevania: Aria of Sorrow', 'Mother 3',
         'Fire Emblem', 'Kirby & the Amazing Mirror', 'Wario Ware, Inc.', 'Mario Kart Super Circuit',
         'Tactics Ogre: The Knight of Lodis', 'Sonic Advance 2']


def header(code, title, units, save_units, last):
    h = bytearray(own_loader.loader_bytes()[:0xC0])
    h[0xA0:0xAC] = title.encode()[:12].ljust(12, b'\0')
    h[0xAC:0xB0] = code.encode()[:4].ljust(4, b'\0')
    h[0xB4], h[0xB5], h[0xB6:0xB8] = 0, 0xC0, b'\0\0'
    h[0xB8:0xBA] = units.to_bytes(2, 'little')
    h[0xBA:0xBC] = save_units.to_bytes(2, 'little')
    h[0xBC] = 1 if save_units else 0
    h[0xBD] = (-sum(h[0xA0:0xBD]) - 0x19) & 0xFF
    h[0xBE], h[0xBF] = 0xCF if last else 0xCE, 0
    return bytes(h)


def main():
    out = pathlib.Path(sys.argv[1])
    n = int(sys.argv[2]) if len(sys.argv) > 2 else len(NAMES)
    names = NAMES[:n]
    img = bytearray(b'\xff' * (3 * BLOCK + n * BLOCK))
    table = b''.join(bytes([0x18, len(x)]) + x.encode() for x in names)
    img[NAME_TABLE:NAME_TABLE + len(table)] = table
    img[0xBE] = 0xCE if n else 0xCF
    item0 = type('I', (), {'size': 3 * BLOCK})()
    img[:3 * BLOCK] = own_loader.item_image(lambda o, k: bytes(img[o:o + k]), item0)
    for k, name in enumerate(names):
        off = (3 + k) * BLOCK
        last = k == n - 1
        if name == gaps.GAP_NAME:
            img[off:off + 0xC0] = header(gaps.GAP_CODE, '(LIBRE)', 1, 0, last)
        else:
            img[off:off + 0xC0] = header('TEST', name.upper()[:12], 1, 8 if k % 3 == 0 else 0, last)
    out.write_bytes(img)
    print(f'{out}: loader + {n} items')


if __name__ == '__main__':
    main()
