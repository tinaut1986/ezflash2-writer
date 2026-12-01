"""Assemble loader/gap_stub.s with devkitARM into ezflash2/gap_stub.bin (committed, used by ezflash2/gaps.py)."""
import pathlib
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
BIN = pathlib.Path(r'C:\devkitPro\devkitARM\bin')


def main():
    with tempfile.TemporaryDirectory() as t:
        o, elf, raw = (pathlib.Path(t) / n for n in ('stub.o', 'stub.elf', 'stub.bin'))
        subprocess.run([str(BIN / 'arm-none-eabi-as'), '-mcpu=arm7tdmi', '-o', str(o),
                        str(ROOT / 'loader' / 'gap_stub.s')], check=True)
        subprocess.run([str(BIN / 'arm-none-eabi-ld'), '-Ttext=0x080000C0', '-o', str(elf), str(o)], check=True)
        subprocess.run([str(BIN / 'arm-none-eabi-objcopy'), '-O', 'binary', str(elf), str(raw)], check=True)
        data = raw.read_bytes()
        print(subprocess.run([str(BIN / 'arm-none-eabi-objdump'), '-d', str(elf)], check=True,
                             capture_output=True, text=True).stdout)
    if len(data) > 0x140:
        sys.exit(f'stub is {len(data)} bytes; it must fit in 0xC0-0x200')
    (ROOT / 'ezflash2' / 'gap_stub.bin').write_bytes(data)
    print(f'ezflash2/gap_stub.bin: {len(data)} bytes')


if __name__ == '__main__':
    main()
