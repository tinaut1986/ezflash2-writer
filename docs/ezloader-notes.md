# EZLoader notes (for our own loader)

Static analysis of the owner's EZLoader (96 KiB, first item on the cart; Thumb code, GCC-style frames).
Addresses are offsets in the EZLoader image (ROM 0x08000000 + offset).

## Cart registers, as the loader uses them

Every write is wrapped in the unlock sequence (`0x09FE0000=0xD200`, `0x08000000=0x1500`,
`0x08020000=0xD200`, `0x08040000=0x1500`, register, `0x09FC0000=0x1500`).

| Register | Use in the loader |
|---|---|
| `0x09880000` | ROM window: offset of the cart shown at `0x08000000`, in 32 KiB units. The list walker (`0x7FA8`, `0x8100`) sets it to step past 32 MiB (`+0x400` per 32 MiB) and resets it to 0. Launching a game = point it at the game. |
| `0x09C40000` | Mode (`0xA4D8`): `0x1500` = flash write access, `0xD200` = normal. |
| `0x09E00000` | Set from a variable (`0xA564`); most likely the SRAM bank for the running game's save. To confirm. |

The routines that change the ROM window run from RAM (they are not called with BL from ROM): code must not run
from the ROM while its window moves. Our loader has to do the same (IWRAM function, then soft reset).

## List walk (`0x8030`-`0x8330`)

- Starts at item 0 (`0x08000000`), follows `+ size(0xB8) << 15` while `0xBE == 0xCE`, stops after `0xCF`.
- Keeps a running sum of `0xBA` (save size): each game's save offset is the sum of the save sizes of the
  games before it, in 4 KiB units (16 KiB units if a flag at `0x03000044` is set).
- So **inserting or removing a game with a save in the middle of the list moves the saves of every later
  game**. Appending at the end is safe. Removing the last game is safe.
- Up to 12 entries per screen page are handled (`cmp #0xB`).

## Still to find

- What `0x09E00000` takes exactly (bank number from the save offset?) and the SRAM size on this cart.
- The launch routine itself (RAM copy) and how it resets (BIOS SoftReset vs jump).
- Whether `0x03000044` / `0x03000048` are settings (save unit, something at `0x08080000`).
