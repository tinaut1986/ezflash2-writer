"""Build a cart image for the emulator: a backup image with our loader in place of the EZLoader.
Usage: make_test_image.py cart.bin loader.gba out.gba [extra.gba "Menu name" ...]  (extra games appended)"""
import pathlib, sys
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from ezflash2 import addgame
from ezflash2.cart import items_from_image

img = bytearray(pathlib.Path(sys.argv[1]).read_bytes())
loader = pathlib.Path(sys.argv[2]).read_bytes()
for i in range(4, len(sys.argv), 2):  # append extra games like addgame.append would
    items = items_from_image(img)
    g = addgame.prepare(pathlib.Path(sys.argv[i]).read_bytes(), sys.argv[i + 1])
    start = items[-1].offset + items[-1].size
    img[start:start + len(g.image)] = g.image
    t = 0xFA00
    while img[t] == 0x18:
        t += 2 + img[t + 1]
    rec = bytes([0x18, len(g.name)]) + g.name.encode()
    img[t:t + len(rec)] = rec
    img[items[-1].offset + 0xBE] = 0xCE
first = items_from_image(img)[0]
if len(loader) > 0xFA00 or first.size < 0x10000:
    sys.exit('loader too big for the reserved area')
area = bytearray(img[:first.size])
area[:0xFA00] = loader.ljust(0xFA00, b'\xff')
hdr = area
hdr[0xB4], hdr[0xB5], hdr[0xB6:0xB8] = 0x80, 0xC0, b'\0\0'
hdr[0xB8:0xBA] = (first.size // 0x8000).to_bytes(2, 'little')
hdr[0xBA:0xBD] = b'\0\0\0'
hdr[0xBD] = (-sum(hdr[0xA0:0xBD]) - 0x19) & 0xFF
hdr[0xBE], hdr[0xBF] = 0xCE, 0x1B
img[:first.size] = area
pathlib.Path(sys.argv[3]).write_bytes(img)
print('items:', [(it.title, it.size // 1024) for it in items_from_image(img)])
