"""Replay EZClient's cart-detect + read-setup sequence (from Free EZ Tool's capture) and read the
start of the EZ-Flash. No erase/program commands: see ezflash2/freezetool_blocks.json.
"""
import json
import pathlib
import sys
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from ezflash2.usbdev import Writer, EP_REPLY

B = json.load(open(pathlib.Path(__file__).resolve().parent.parent / 'ezflash2' / 'freezetool_blocks.json'))['blocks']
w = Writer()


def run(block):
    out = []
    for p in block:
        w.cmd(p, settle=0)
        if p[0] == 0x1A:
            out.append(bytes(w.dev.read(EP_REPLY, 64, timeout=1000))[:2].hex())
    return out


def cb1(a1, a2, a3):
    for p in ([0x19, 0, 0, 0xFF, 0xFF, 0xD2], [0x19, 0, 0, 0, 0xFF, 0x15], [0x19, 0, 0, 1, 0xFF, 0xD2],
              [0x19, 0, 0, 2, 0xFF, 0x15], [0x19, 0, 0, a1, a2, a3], [0x19, 0, 0, 0xFE, 0xFF, 0x15]):
        w.cmd(p, settle=0)


w.cmd(b'\x05'); cb1(0xC4, 0, 0); cb1(0xE2, 0xFF, 0x15); w.cmd(b'\x06')
r2 = run(B['cb2_detect'])
print('detect replies:', r2)
print('cart present (Free EZ Tool test):', r2[14:18] == ['1222', '0022', '1222', '0022'])
cb1(0xE2, 0xFF, 0xD2); w.cmd(b'\x05')
r3 = run(B['cb3'])
print('cb3 replies (unique):', sorted(set(r3)))
w.cmd(b'\x06'); w.cmd(b'\x05'); cb1(0xC4, 0, 0); cb1(0xE2, 0xFF, 0x15); run(B['cb4_amd_reset']); cb1(0xE2, 0xFF, 0xD2)
h = w.read(0, 256); h2 = w.read(0, 256)
w.cmd(b'\x06')
print('repeatable:', h == h2)
for k in range(0, 0xC0, 16):
    c = h[k:k + 16]
    print(f'{k:04X}: {c.hex(" ")}  {"".join(chr(x) if 32 <= x < 127 else "." for x in c)}')
