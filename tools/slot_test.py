"""Empty-slot bus test. With no cart, nothing drives AD0-15 after the address phase, so every halfword
of a read should equal the latched halfword address (held by bus capacitance). If the value decays
bit by bit, something in the slot is leaking (moisture, residue, damaged pins). Read-only.
"""
import pathlib
import sys
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from ezflash2 import usbdev, firmware  # noqa: E402
from ezflash2.usbdev import Writer  # noqa: E402

print('writer:', usbdev.ensure_warm(firmware.load_stored()))
w = Writer()
ok = True
with w:
    for off in (0x0001000, 0x0002AA8, 0x0123440, 0x0FFFFC0, 0x1FFFFC0):
        rs = [w.read(off, 64) for _ in range(3)]
        exp = (off // 2) & 0xFFFF
        words = [int.from_bytes(rs[0][i:i + 2], 'little') for i in range(0, 64, 2)]
        good = all(x == exp for x in words) and rs[0] == rs[1] == rs[2]
        ok &= good
        print(f'{off:#09x} expect {exp:04X}: {"OK" if good else "BAD"}  ' +
              ' '.join(f'{x:04X}' for x in words[:8]))
w.release()
print('slot OK' if ok else 'slot leaking or not empty: let it dry / clean it and try again')
