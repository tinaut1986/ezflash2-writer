"""Command-line backup of an EZ-Flash II (two passes compared). Read-only.

Usage: ez_dump.py out_dir [mib]          dump from the cart into out_dir/ezflash2-backup-<date>
       ez_dump.py --split image.bin      re-split an existing image (no hardware)
"""
import pathlib
import sys
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from ezflash2.backup import backup, write_items, BackupError, MIB  # noqa: E402

if __name__ == '__main__':
    if sys.argv[1] == '--split':
        img = pathlib.Path(sys.argv[2])
        print(write_items(img.read_bytes(), img.parent))
    else:
        size = (int(sys.argv[2]) if len(sys.argv) > 2 else 32) * MIB
        try:
            out = backup(sys.argv[1], size,
                         progress=lambda d, t, ph: print(f'\r{ph}: {d * 100 // t}%', end='', flush=True))
        except BackupError as e:
            sys.exit(f'\n{e}')
        print(f'\nsaved to {out}')
