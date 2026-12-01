#!/bin/sh
# Build the loader as a multiboot image (runs from EWRAM, so it can move the cart's ROM window).
set -e
export PATH=/c/devkitPro/devkitARM/bin:/c/devkitPro/tools/bin:$PATH
cd "$(dirname "$0")"
arm-none-eabi-gcc -O2 -mthumb -mthumb-interwork -Wall -specs=gba_mb.specs -I/c/devkitPro/libgba/include \
    source/*.c -L/c/devkitPro/libgba/lib -lgba -o ezloader.elf
arm-none-eabi-objcopy -O binary ezloader.elf ezloader.gba
gbafix ezloader.gba -t"EZLOADER2" -c"EZL2" -m"00" >/dev/null
ls -la ezloader.gba
