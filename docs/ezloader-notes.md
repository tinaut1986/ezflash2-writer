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

## SRAM (saves), confirmed with the writer 2026-12-01

- 256 KiB (2 Mbit) of SRAM. The GBA/writer SRAM window is 64 KiB.
- `0x09C00000` (EZClient's halfword `0xE00000`) = start of the 64 KiB window in **4 KiB units**; it wraps at
  `0x40`. Value 8 shows the same data as value 0 shifted by 32 KiB. Same unit as the loader's save offsets
  (`0xBA` running sum), so a game's save lives at SRAM `save_offset * 4 KiB`.
- Writer: command `03 lo hi` streams bytes from the window (`EZCart.read_sram` reads all 256 KiB).
- The owner's SRAM holds no recognisable save (no Pokemon sector signatures, no FF bytes at all): it looks
  like power-on garbage, so the cart battery is probably flat.
- `0x09E00000`, used by the EZLoader, is still unexplained (maybe the window register seen from the GBA side).

## Launch, confirmed on hardware 2026-12-01

Our loader (`loader/`, started from the EZLoader as a list item) boots FF6 Advance with: SRAM window
`0x09C00000 = save offset (4 KiB)`, mode `0x09C40000 = 0xD200`, ROM window `0x09880000 = offset >> 15`,
then BIOS SoftReset with `0x03007FFA = 0` - all from EWRAM. `0x09E00000` was not needed.

## Still to find

- What `0x09E00000` takes exactly (bank number from the save offset?) and the SRAM size on this cart.
- Whether `0x03000044` / `0x03000048` are settings (save unit, something at `0x08080000`).
