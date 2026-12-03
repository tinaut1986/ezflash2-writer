"""Offline test of the FLASH/EEPROM save patch (ezflash2/savepatch.py) on a folder of GBA ROMs.
Run: python -m pytest tests/test_save_patch_roms.py --roms folder   (every *.gba under it that saves with FLASH or EEPROM)

For each ROM: addgame.prepare patches it (or reports it unsupported); only the expected places change
before the end of the game's data; our routines follow it; preparing the result again changes nothing;
the save position written by placed_image is the one the code then holds."""
import pathlib
import struct
import sys
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from ezflash2 import addgame, savepatch  # noqa: E402


def test_save_patch_on_roms(roms_dir):
    folder = roms_dir
    ok = unsupported = 0
    for f in sorted(folder.rglob('*.gba')):
        rom = f.read_bytes()
        if len(rom) < 0x200 or rom[0xB2] != 0x96:
            continue
        libs = savepatch.save_libraries(rom)
        label, typ, _ = addgame.detect_save(rom)
        if typ is not None:
            continue                                  # SRAM or no save: not patched
        try:
            g = addgame.prepare(rom, 'test')
        except savepatch.SavePatchError as e:
            print('unsupported:', f.name, e)
            unsupported += 1
            continue
        img = g.image
        pad = rom[-1]
        end = len(rom.rstrip(bytes([pad]))) if pad in (0, 0xFF) else len(rom)
        changed = [i for i in range(0xC0, end) if img[i] != rom[i]]
        patched_here = savepatch.MAGIC in img[end:]
        if patched_here:
            # our routines after the data, and before it only: jumps (<= 10 bytes), chip table entries, ID function
            assert len(changed) <= 120, (f.name, len(changed))
            at = img.find(savepatch.MAGIC, end)
            offs = struct.unpack_from('<8H', img, at + 8)
            for s, _, _ in savepatch.flash_chips(rom):
                assert struct.unpack_from('<I', img, s)[0] == 0x08000001 + at + offs[0], f.name
        else:
            assert not changed, (f.name, 'already patched: kept as it is')
        # idempotent: preparing the prepared image again gives the same game bytes
        g2 = addgame.prepare(img, 'test')
        assert g2.image[0xC0:] == img[0xC0:len(g2.image)] and g2.image[0xBA] == img[0xBA], f.name
        # save position
        placed = addgame.placed_image(g, 8)
        if savepatch.base_sites(img):
            assert savepatch.save_base(placed) == 8, f.name
        units = img[0xBA]
        assert units == (32 if label == 'FLASH1M' else 16 if label.startswith('FLASH') else 2), (f.name, units)
        ok += 1
        print('ok:', f.name, label, 'units', units, 'patched' if patched_here else 'kept')
    print(f'{ok} ok, {unsupported} unsupported')
