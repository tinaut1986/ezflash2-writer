"""Build the project's GBA loader (loader/) with devkitARM and copy it into the app (ezflash2/own_loader.gba).

The app installs it as item 0 of the cart in place of the EZLoader (ezflash2/own_loader.py). It must end
before the name table at 0xFA00, which stays where the EZLoader had it.
"""
import os
import pathlib
import shutil
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
DKP = pathlib.Path(os.environ.get('DEVKITPRO', r'C:\devkitPro'))
BIN = DKP / 'devkitARM' / 'bin'
LIMIT = 0xFA00


def main():
    src = ROOT / 'loader' / 'source'
    out = ROOT / 'loader'
    env = dict(os.environ)
    env['PATH'] = str(BIN) + os.pathsep + str(DKP / 'tools' / 'bin') + os.pathsep + env.get('PATH', '')
    subprocess.run([str(BIN / 'arm-none-eabi-gcc'), '-O2', '-mthumb', '-mthumb-interwork', '-Wall',
                    '-specs=gba_mb.specs', f'-I{DKP / "libgba" / "include"}', *map(str, sorted(src.glob('*.c'))),
                    f'-L{DKP / "libgba" / "lib"}', '-lgba', '-o', str(out / 'ezloader.elf')], check=True, env=env)
    subprocess.run([str(BIN / 'arm-none-eabi-objcopy'), '-O', 'binary', str(out / 'ezloader.elf'),
                    str(out / 'ezloader.gba')], check=True, env=env)
    subprocess.run([str(DKP / 'tools' / 'bin' / 'gbafix'), str(out / 'ezloader.gba'), '-tEZLOADER2', '-cEZL2', '-m00'],
                   check=True, env=env, stdout=subprocess.DEVNULL)
    size = (out / 'ezloader.gba').stat().st_size
    if size > LIMIT:
        sys.exit(f'loader is {size:#x} bytes: it must end before the name table at {LIMIT:#x}')
    shutil.copyfile(out / 'ezloader.gba', ROOT / 'ezflash2' / 'own_loader.gba')
    print(f'ezflash2/own_loader.gba: {size} bytes ({LIMIT - size} to spare before 0xFA00)')


if __name__ == '__main__':
    main()
