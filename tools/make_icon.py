"""Draw the app icon: packaging/icon.png (1024), icon.ico, icon.icns, and ezflash2/icon.png (256, used by the
window). An original design: a generic cartridge with a cut corner, a lightning bolt on its label (the
"flash"), gold contacts. Needs Pillow.

    python tools/make_icon.py
"""
import pathlib

from PIL import Image, ImageDraw, ImageFilter

ROOT = pathlib.Path(__file__).resolve().parent.parent
S = 4096                                    # drawn big, then scaled down for clean edges


def px(v):
    return int(v * S / 1024)


def poly(points):
    return [(px(x), px(y)) for x, y in points]


def vertical_gradient(box, top, bottom):
    x0, y0, x1, y1 = box
    g = Image.new('RGBA', (x1 - x0, y1 - y0))
    d = ImageDraw.Draw(g)
    for y in range(y1 - y0):
        t = y / max(1, y1 - y0 - 1)
        d.line([(0, y), (x1 - x0, y)], fill=tuple(int(a + (b - a) * t) for a, b in zip(top, bottom)) + (255,))
    return g


def draw():
    img = Image.new('RGBA', (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    # app tile: the app's dark surface
    d.rounded_rectangle([px(40), px(40), px(984), px(984)], px(210), fill='#1e2024')

    # soft shadow under the cartridge
    shadow = Image.new('RGBA', (S, S), (0, 0, 0, 0))
    body = [(232, 196), (700, 196), (792, 288), (792, 872), (232, 872)]
    ImageDraw.Draw(shadow).polygon(poly([(x + 10, y + 26) for x, y in body]), fill=(0, 0, 0, 150))
    img = Image.alpha_composite(img, shadow.filter(ImageFilter.GaussianBlur(px(22))))

    # cartridge body (cut top-right corner) with a light vertical gradient
    mask = Image.new('L', (S, S), 0)
    ImageDraw.Draw(mask).polygon(poly(body), fill=255)
    grad = vertical_gradient((0, 0, S, S), (214, 219, 227), (168, 175, 186))
    img.paste(grad, (0, 0), mask)
    d = ImageDraw.Draw(img)
    d.line(poly(body + [body[0]]), fill='#8b919a', width=px(6), joint='curve')

    # grip ridges at the top
    for x in range(292, 640, 44):
        d.rounded_rectangle([px(x), px(226), px(x + 22), px(262)], px(8), fill='#9aa1ab')

    # label: the app's blue, with a white lightning bolt
    label = [px(282), px(300), px(742), px(676)]
    lmask = Image.new('L', (S, S), 0)
    ImageDraw.Draw(lmask).rounded_rectangle(label, px(44), fill=255)
    img.paste(vertical_gradient((0, 0, S, S), (74, 147, 248), (35, 105, 214)), (0, 0), lmask)
    d = ImageDraw.Draw(img)
    bolt = [(556, 342), (408, 512), (500, 512), (452, 640), (612, 448), (520, 448), (580, 342)]
    glow = Image.new('RGBA', (S, S), (0, 0, 0, 0))
    ImageDraw.Draw(glow).polygon(poly(bolt), fill=(255, 255, 255, 160))
    img = Image.alpha_composite(img, glow.filter(ImageFilter.GaussianBlur(px(14))))
    d = ImageDraw.Draw(img)
    d.polygon(poly(bolt), fill='#ffffff')

    # contacts at the bottom edge
    d.rounded_rectangle([px(282), px(742), px(742), px(842)], px(18), fill='#2a2d33')
    for i in range(9):
        x = 300 + i * 49
        d.rounded_rectangle([px(x), px(760), px(x + 32), px(842)], px(6), fill='#d9a441')
    return img


def main():
    img = draw()
    out = ROOT / 'packaging'
    out.mkdir(exist_ok=True)
    big = img.resize((1024, 1024), Image.LANCZOS)
    big.save(out / 'icon.png')
    big.save(out / 'icon.ico', sizes=[(s, s) for s in (16, 24, 32, 48, 64, 128, 256)])
    big.save(out / 'icon.icns')
    img.resize((256, 256), Image.LANCZOS).save(ROOT / 'ezflash2' / 'icon.png')
    print('packaging/icon.png, icon.ico, icon.icns, ezflash2/icon.png')


if __name__ == '__main__':
    main()
