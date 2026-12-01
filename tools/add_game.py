"""Append a .gba to the end of the EZLoader list. Usage: add_game.py game.gba "Menu name" [--dry-run]"""
import pathlib
import sys
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from ezflash2.cart import EZCart  # noqa: E402
from ezflash2 import addgame, contacts  # noqa: E402

rom = pathlib.Path(sys.argv[1]).read_bytes()
game = addgame.prepare(rom, sys.argv[2] if len(sys.argv) > 2 else '')
print(f'{game.title} {game.code} "{game.name}" save={game.save} {len(game.image)} bytes')
with EZCart() as c:
    res = contacts.test(cart=c)
    if not res['ok']:
        sys.exit(contacts.describe(res))
    items = c.items()
    p = addgame.plan(c, game, items)
    print(f'at 0x{p.start:07X}, erase {[hex(b) for b in p.erase_blocks]}, name at 0x{p.name_off:X}, '
          f'link after {p.prev.title}')
    if '--dry-run' in sys.argv:
        sys.exit(0)
    addgame.append(c, game, items, progress=lambda d, t, ph: print(f'\r{ph} {d * 100 // t}%  ', end='', flush=True))
    print()
    for it in c.items():
        print(f'  0x{it.offset:07X} {it.size // 1024:6d} KB  {it.title:12s} {it.code:4s} last={it.last} '
              f'header_ok={it.header_ok}')
    t = c.read(addgame.NAME_TABLE, 0x80)
    print('name table:', t[:t.index(b'\xff')] if b'\xff' in t else t)
