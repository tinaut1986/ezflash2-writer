"""Build the open EZ-Writer firmware with SDCC and copy the Intel HEX next to the app.

    python firmware/build.py

Output: ezflash2/ezwriter_open.hex (committed, so the app does not need SDCC).
"""
import os
import pathlib
import shutil
import subprocess
import sys

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parent
OUT = HERE / 'build'
DEST = ROOT / 'ezflash2' / 'ezwriter_open.hex'
RAM_END = 0x1B40  # AN2131 program RAM: 0x0000-0x1B3F (the rest aliases endpoint buffers)


def tool(name):
    found = shutil.which(name)
    if found:
        return found
    for base in (os.environ.get('SDCC_HOME'), r'C:\Program Files\SDCC', r'C:\Program Files (x86)\SDCC'):
        if base and (pathlib.Path(base) / 'bin' / (name + '.exe')).is_file():
            return str(pathlib.Path(base) / 'bin' / (name + '.exe'))
    sys.exit(f'{name} not found: install SDCC (winget install SDCC.SDCC) or set SDCC_HOME')


def main():
    OUT.mkdir(exist_ok=True)
    cmd = [tool('sdcc'), '-mmcs51', '--model-small', '--opt-code-speed',
           '--code-loc', '0x0000', '--code-size', '0x1A00',
           '--xram-loc', '0x1B00', '--xram-size', '0x40', '--iram-size', '256',
           '-o', str(OUT) + os.sep, str(HERE / 'ezwriter.c')]
    env = dict(os.environ)  # sdcpp runs cc1 from the SDCC bin folder: it must be on PATH
    env['PATH'] = str(pathlib.Path(cmd[0]).parent) + os.pathsep + env.get('PATH', '')
    subprocess.run(cmd, check=True, env=env)
    ihx = OUT / 'ezwriter.ihx'
    top = 0
    for line in ihx.read_text().splitlines():
        b = bytes.fromhex(line[1:])
        if b[3] == 0:
            top = max(top, ((b[1] << 8) | b[2]) + b[0])
    if top > RAM_END:
        sys.exit(f'image ends at {top:#06x}, past the AN2131 program RAM ({RAM_END:#06x})')
    shutil.copyfile(ihx, DEST)
    print(f'{DEST.relative_to(ROOT)}: image ends at {top:#06x}')


if __name__ == '__main__':
    main()
