"""Assemble loader/save_patch.s with devkitARM into ezflash2/save_patch.bin (committed, used by
ezflash2/savepatch.py to make FLASH and EEPROM games save in the cart's SRAM)."""
import pathlib
import subprocess
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
BIN = pathlib.Path(r'C:\devkitPro\devkitARM\bin')


def main():
    with tempfile.TemporaryDirectory() as t:
        o, elf, raw = (pathlib.Path(t) / n for n in ('p.o', 'p.elf', 'p.bin'))
        subprocess.run([str(BIN / 'arm-none-eabi-as'), '-mcpu=arm7tdmi', '-o', str(o),
                        str(ROOT / 'loader' / 'save_patch.s')], check=True)
        subprocess.run([str(BIN / 'arm-none-eabi-ld'), '-Ttext=0x08000000', '-o', str(elf), str(o)], check=True)
        subprocess.run([str(BIN / 'arm-none-eabi-objcopy'), '-O', 'binary', str(elf), str(raw)], check=True)
        data = raw.read_bytes()
        print(subprocess.run([str(BIN / 'arm-none-eabi-objdump'), '-d', str(elf)], check=True,
                             capture_output=True, text=True).stdout)
    (ROOT / 'ezflash2' / 'save_patch.bin').write_bytes(data)
    print(f'ezflash2/save_patch.bin: {len(data)} bytes')


if __name__ == '__main__':
    main()
