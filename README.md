# ezflash2-writer

A modern Windows 10/11 (64-bit) replacement for the EZ-Flash II USB writer software (EZClient v3.26),
whose 32-bit unsigned drivers do not load on current Windows.

## App (v0.3)

![EZ-Flash II Writer](docs/img/app-0.3.png)

- Detects the writer (no device / no driver / cold / ready) and loads its firmware by itself when it is plugged in.
- Two writer firmwares (Settings > Advanced): the project's **open firmware** (`firmware/ezwriter.c`, shipped
  as `ezflash2/ezwriter_open.hex`, the default; about 1.6x faster reads than the original) or the **original**,
  which is not shipped: point the app at your EZClient `.zip` (or `ezwinit.sys`) once; it is extracted and kept
  in `%LOCALAPPDATA%\EZFlash2Writer`.
- Reads the EZ-Flash II loader list (title, code, size, position, header check) and the used/free space.
- Full backup (32 MB image read twice and compared, plus each item as `.gba` and a `contents.json` with hashes).
- Export selected items (each read twice and compared).
- Spanish and English (Settings > Language, applied at the next start). Strings go through
  `ezflash2.i18n.tr`; a language is one `ezflash2/locale/<code>.json` (check it with `tools/i18n_keys.py`).
- Contact test (data lines and high address lines), also run before every read or write.
- **Add a game** to the end of the list. Games that save with **FLASH or EEPROM** are patched to save in the
  cart's battery SRAM (`ezflash2/savepatch.py`, routines in `loader/save_patch.s`): FLASH_V121-V126,
  FLASH512_V130-V131, FLASH1M_V102-V103 (128 KiB, two banks through the SRAM window register) and
  EEPROM_V120-V124 (V126 untried, V111 not supported). ROMs already patched for SRAM are kept as they are.
  The save space (256 KiB) is checked before adding.
- **Export / import a game's save** (right click on the game; `ezflash2/saves.py`): the game's area of the
  SRAM as a `.sav` file, or a `.sav` written back into it (a smaller file is padded with FF; a snapshot of the
  SRAM is taken first, and the write is checked against the whole SRAM before and after). SRAM and FLASH games
  keep the chip's layout; games patched from EEPROM keep the 8-byte blocks byte-reversed (GBATA layout).
- **Original cartridges** (`ezflash2/original.py`): recognised from the header alone, before anything is
  written (the EZ-Flash detection writes to addresses that are an original cart's EEPROM range). The ROM
  size is found where reads stop looking like ROM; **Export ROM** reads it twice and compares. The save
  type comes from the library name in the ROM. Saves export and import: SRAM; EEPROM (512 B / 8 KiB, size
  detected) with firmware 1.3 (command `34`); FLASH 64/128 KiB with firmware 1.4 (command `35`: chip erase,
  then each byte programmed and checked; Atmel chips are not done yet). A copy of the cart's save is kept
  before an import. Tested: Super Mario Advance (EEPROM 512 B), Golden Sun (FLASH, SST 39VF512).
- The usage bar outlines the selected games and fades the rest; clicking a part selects its row.
- **Remove any game**: later games move up to close the gap and their saves move with them in SRAM.
  **Restore snapshot** undoes any edit.
- **Free gaps**: removing a game leaves its space as a free gap (`ezflash2/gaps.py`): nothing after it moves, and
  a new game goes into the gap where it fits best. **Compact** moves the games together so the free space ends
  up at the end. Gaps show as empty space in the usage bar.
  A FLASH1M game patched by EZClient has its save position in SRAM written into its code (`ezflash2/savepatch.py`);
  when compacting moves that save, the position in the code is moved with it.
- **Own loader** (Settings > Advanced, on by default): the next write replaces the EZLoader with the project's
  loader (`loader/`, `ezflash2/own_loader.gba`) as item 0, same size, so no game moves; it hides free gaps.
  A newer build of the loader replaces an older one the same way. The menu is drawn in bitmap mode with
  anti-aliased DejaVu fonts (`tools/build_font.py`), about 22 KB; the item keeps the EZLoader's 96 KiB so
  the first game does not move (the code must end before the name table at 0xFA00).
  A copy of the EZLoader is kept in `%LOCALAPPDATA%\EZFlash2Writer\ezloader_original` plus the block-0 snapshot. Before writing, the erase blocks that will change are saved as a
  snapshot under `Documents\EZFlash2Writer`; every write is read back and verified.

Setup (once): WinUSB on both `0547:2131` and `0548:1005` with [Zadig](https://zadig.akeo.ie/), then

```
pip install -r requirements.txt
pythonw ezflash2_writer.pyw      (or: python -m ezflash2)
```

## What the hardware is

The writer uses an Anchor Chips / Cypress **EZ-USB AN2131** (an 8051 with USB) and has no EEPROM firmware.

| Stage | VID:PID | Original driver | What it is |
|---|---|---|---|
| Cold (just plugged in) | `0547:2131` | `ezwinit.sys` | Bare AN2131 waiting for firmware ("EZ-Writer Initialization") |
| Warm (after upload) | `0548:1005` | `ezwriter.sys` | The real writer ("EZ-Writer") |

The original `ezwinit.sys` holds the firmware as an `INTEL_HEX_RECORD` array (Cypress loader sample). It
uploads it with vendor request `0xA0` (hold the 8051 in reset via CPUCS `0x7F92`, write RAM, release),
and the device re-enumerates as `0548:1005`.

Warm descriptors (from the firmware): one interface, class FF, 14 bulk endpoints (`0x01`-`0x07` OUT,
`0x81`-`0x87` IN), 64 bytes each, bus-powered 200 mA.

The same package also covers EZ-Writer2 (`0547:2130` -> `0548:2105`, `ezwinit2.sys`) and EZ-Writer3
(TI TUSB3210, `0451:2136` -> `0550:1007`).

## Layout

- `tools/extract_fw.py` - pulls the firmware out of `ezwinit.sys` into Intel HEX (`fw/`, not committed).
- `tools/load_fw.py` - uploads that firmware to the cold writer over WinUSB (pyusb + libusb-package). Tested: the device comes back as `0548:1005` "EZ-Writer fujitsu".
- `tools/dis8051.py`, `tools/pe_dis.py`, `tools/pe_xrefs.py` - analysis helpers (8051 with EZ-USB register names; x86 PE).
- `tools/read_header.py`, `tools/dump_rom.py` - read-only: GBA header check and full ROM dump (size probe, two passes compared).
- `ezflash2/` - the package: `usbdev.py` (writer state, sessions, bus primitives), `firmware.py` (extract/upload),
  `cart.py` (EZ-Flash II detect, pages, item list), `backup.py` (backup/export), `gui.py` (the app).
- `tools/ez_probe.py`, `tools/ez_dump.py` - EZ-Flash detect/header check and full dump + per-item split.
- `ezflash2/freezetool_blocks.json` - EZClient command blocks captured by Free EZ Tool (GPLv2).
- `docs/protocol.md` - the USB protocol as far as it is known.
- `firmware/` - open AN2131 firmware in C (SDCC: `winget install SDCC.SDCC`, then `python firmware/build.py`).
- `tools/fw_check.py` - read-only comparison of the open firmware against the original on the same cart.
- `tools/fw_write_test.py` - erase/program/SRAM test in free space, everything put back and verified.
- `tools/build_loader.py`, `tools/build_gap_stub.py` - build the GBA loader and the free-gap stub (devkitARM).
- `tools/build_save_patch.py` - builds the FLASH/EEPROM save routines (`ezflash2/save_patch.bin`).
- `tools/build_font.py` - rasterizes the loader's fonts into `loader/source/font_data.c` (Pillow; the result is committed).
- `tools/loader_preview.py` - a small cart image with made-up games and a gap, to look at the loader in mGBA.
- `tests/test_gaps.py`, `tests/test_own_loader.py`, `tests/test_savepatch.py` - offline tests on a cart image;
  `tests/test_save_patch_roms.py` - the save patch over a folder of ROMs.
  `tests/test_saves.py` - save export/import helpers (no cart needed).

## Plan

1. Firmware upload from Windows 11 with WinUSB (Zadig) + libusb.
2. Find the writer's protocol (disassemble the 8051 firmware and `EZClient.exe`, or capture USB in an XP VM).
3. Full dump of the cart (the loader/menu lives in flash) before writing anything.
4. Own writer tool, then the extra features.
