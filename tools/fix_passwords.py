"""Clear the EZLoader password entries (8 zero bytes = no password) of every listed game that has none.
Only clears bits (FF -> 00), no erase. Usage: fix_passwords.py [--dry-run]"""
import pathlib
import sys
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from ezflash2.cart import EZCart  # noqa: E402
from ezflash2.addgame import password_table, _program_bits  # noqa: E402
from ezflash2.flash import Flasher  # noqa: E402

with EZCart() as c:
    items = c.items()
    base = password_table(c)
    table = c.read(base // 64 * 64, 0x200)[base % 64:]
    todo = []
    for i, it in enumerate(items[1:]):
        e = table[i * 8:i * 8 + 8]
        print(f'game {i} {it.title:12s} entry {e.hex(" ")}')
        if e == b'\xff' * 8:
            todo.append((i, it))
    if '--dry-run' in sys.argv or not todo:
        sys.exit(0)
    f = Flasher(c)
    for i, it in todo:
        _program_bits(f, c, base + i * 8, b'\0' * 8)
        print(f'cleared entry {i} ({it.title})')
    f.read_mode()
    print('now:', c.read(base // 64 * 64, 64)[base % 64:base % 64 + 8 * len(items)].hex(' '))
