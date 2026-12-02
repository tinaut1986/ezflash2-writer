# EZ-Flash II Writer

A modern replacement for **EZClient**, the software of the EZ-Flash II USB writer (EZ-Writer) for the Game Boy
Advance, whose 32-bit unsigned drivers no longer load. It runs on Windows, Linux and macOS, writes games to the
EZ-Flash II, and also reads and writes **original cartridges**: dump the ROM, back up and restore the save.

![EZ-Flash II Writer](docs/img/app.png)

## What it does

**EZ-Flash II cartridge**

- Shows the games on the cart (menu name, title, code, size, position) and how full it is; the usage bar marks
  the selected game, and clicking a part of it selects that game.
- **Add games**, one or several at once (also by dropping ROM files on the window): the *Añadir juegos* window
  shows each game, its menu name (editable), where it will go and whether it fits. Each ROM can take an
  **IPS, UPS or BPS patch** (translations, hacks; UPS and BPS are checked against the ROM they are made for).
  Games that save with FLASH or EEPROM are adapted to save in the cart's battery SRAM, as EZClient did
  (FLASH, FLASH512, FLASH1M and EEPROM libraries; EEPROM_V111 is not supported).
- **Remove a game**: its space becomes a free gap that the next game that fits will use. **Compact** moves the
  games together so all the free space ends up at the end; their saves move with them.
- **Export / import a game's save** (`.sav`) from the row of the selected game or the right-click menu;
  **Herramientas > Exportar todas las partidas** saves every game's `.sav` and the whole SRAM at once.
- **Own loader** (on by default): a menu for the GBA with a light theme, readable on a GBA without a backlight,
  that hides free gaps. It replaces the EZLoader in the same space, so no game moves. **SELECT** opens its
  settings: the cart's **date and time** (the clock games such as Pokémon Ruby/Sapphire/Emerald use) and the
  **language** (Spanish, English, French, German, Italian, Portuguese; kept in the last 4 KiB of the SRAM,
  which is why saves can use 252 of the 256 KiB). The app gives it its own language when it installs it.
- **Cartridge clock** (Herramientas > Reloj de la tarjeta): read the clock of the EZ-Flash II or of an original
  cart and set it to the PC's time (which also clears the "battery has run dry" flag games show).
- **Full backup** of the cart (32 MB and the 256 KiB of saves, read twice and compared) and **export of the ROMs**.

**Box art and game details** (optional, Ajustes > General): from libretro's public databases (No-Intro list
and libretro-thumbnails, downloaded from GitHub and kept on the PC): the full name and region in the list; box
art, title screen, an in-game picture (click to enlarge), genre, developer, year and players in a side panel;
menu names and export file names from the real game name. An original cart's dump is checked against No-Intro.

**Original cartridges**

- Recognised from their header without writing anything to them.
- **Export ROM** (size detected, read twice and compared).
- **Export / import the save**: SRAM, EEPROM (512 B or 8 KiB, detected) and FLASH (64 or 128 KiB; Atmel chips
  are not done yet). The cart's current save is copied before an import. Tested with Super Mario Advance
  (EEPROM) and Golden Sun (FLASH).

**Safety**

- Before any change, the blocks that will change (and the SRAM when it changes) are saved as a **snapshot**;
  **Herramientas > Restaurar instantánea** puts them back. Every write is read back and verified.
- A **contact test** runs before every read or write: a dirty cart or slot is reported instead of being written
  from the wrong address. If a cart reads badly, clean its contacts (and the writer's slot) with isopropyl alcohol.

**Writer and app**

- Loads the writer's firmware by itself when it is plugged in. The project's **open firmware** is the default
  (faster, and needed for original-cart saves); EZClient's original firmware can be used instead if you point
  the app at your EZClient package once (it is not distributed).
- Spanish and English; dark and light themes (or the system's, followed live) with a choice of accent colour
  (Ajustes > General). Updates itself on Windows and Linux.

## Install

Download the package for your system from [Releases](https://github.com/tinaut1986/ezflash2-writer/releases);
no Python needed.

- **Windows** (10/11, 64-bit): `EZFlash2Writer-X.Y.Z-win-x64-setup.exe`, installed for your user (no administrator
  rights). The writer needs the WinUSB driver once for each of its two USB identities: `0547:2131` (just plugged
  in, no firmware) and `0548:1005` (after the app loads its firmware). When the app says there is no driver,
  **Instalar driver USB…** opens the bundled [Zadig](https://zadig.akeo.ie/) with WinUSB selected: pick the
  EZ-Writer and click *Install Driver*.
- **Linux** (x86-64): `EZFlash2Writer-X.Y.Z-linux-x86_64.AppImage`; `chmod +x` it and run it. To use the writer
  without root, install the udev rule once
  ([`packaging/linux/60-ezflash2-writer.rules`](packaging/linux/60-ezflash2-writer.rules)):
  `sudo cp 60-ezflash2-writer.rules /etc/udev/rules.d/ && sudo udevadm control --reload && sudo udevadm trigger`.
- **macOS**: `EZFlash2Writer-X.Y.Z-mac-arm64.dmg` (Apple Silicon) or `-mac-x64.dmg` (Intel). It is not signed: the
  first time, right click the app > Open. Not tested with the writer yet.

The Linux and macOS builds are made automatically but have not been tried with the hardware yet.

**Updates** (Ajustes > Actualizaciones): the app checks GitHub at start-up and every 6 hours. On Windows and with
the AppImage it downloads the new version and installs it when you click *Reiniciar e instalar*; on macOS it
tells you and opens the release page. Beta versions are optional.

## Using it

1. Plug in the writer. The app loads its firmware (the device reconnects once) and shows *Grabador listo*.
2. Insert a cartridge: the app notices it and reads it (and empties the list when it comes out; Ajustes >
   General). **Leer tarjeta** reads it again by hand.
3. Select a game: the row under the usage bar shows what you can do with it (also on right click).
   **Añadir juego…** adds a ROM; **Herramientas** has the full backup, restoring a snapshot, compacting, the
   contact test and the snapshot folder.

Snapshots and backups go to `Documents/EZFlash2Writer` (Ajustes > General); the app keeps the last 10 snapshots.

## From source

Python 3.10 or later:

```
pip install -r requirements.txt
python -m ezflash2          (or: pythonw ezflash2_writer.pyw on Windows)
```

On Windows install WinUSB with Zadig for `0547:2131` and `0548:1005`; on Linux, the udev rule above.

### Building and releasing

`.github/workflows/build-release.yml` (the same scheme as llm-browser): pushing a `vX.Y.Z` tag runs the tests,
builds the packages and publishes a GitHub Release.

| Package | Built with |
|---|---|
| Windows installer | PyInstaller (`packaging/ezflash2.spec`) + Inno Setup (`packaging/installer.iss`), with Zadig 2.9 |
| Linux AppImage | PyInstaller + appimagetool (`packaging/linux/`) |
| macOS `.dmg` (arm64, x64) | PyInstaller (`.app`) + hdiutil |

A tag on `main` is a stable release; a tag on an unmerged `release/*` branch is a beta; a manual run only builds.
The version and channel are baked into the build (`ezflash2/_build.py`). Release notes:
`docs/release-notes/vX.Y.Z.md` (English) and `vX.Y.Z.es.md`, which the updater shows. The app reads releases
without logging in, so the repository must be public for updates to work.

Locally: `python -m PyInstaller --noconfirm packaging/ezflash2.spec` builds `dist/EZFlash2Writer/`. The icon is
drawn by `tools/make_icon.py` (Pillow).

## How it works

The writer is an Anchor Chips / Cypress **EZ-USB AN2131** (an 8051 with USB) with no firmware of its own:

| Stage | VID:PID | What it is |
|---|---|---|
| Just plugged in | `0547:2131` | Bare AN2131 waiting for firmware ("EZ-Writer Initialization") |
| After the upload | `0548:1005` | The writer ("EZ-Writer fujitsu", or "EZ-Writer open firmware") |

The firmware is uploaded with vendor request `0xA0` (8051 held in reset through CPUCS `0x7F92`) and the device
reconnects with its new identity. The USB protocol, as far as it is known, is in
[`docs/protocol.md`](docs/protocol.md); the EZLoader's list and menu in [`docs/ezloader-notes.md`](docs/ezloader-notes.md).

- **Open firmware** (`firmware/ezwriter.c`, SDCC): the original's commands plus counted reads that cross 128 KiB
  windows, erases in the firmware, a status command, and the commands for original carts' EEPROM (`34`) and
  FLASH saves (`35`). Built with `python firmware/build.py`; the result, `ezflash2/ezwriter_open.hex`, is committed.
- **Own loader** (`loader/`, devkitARM): a bitmap-mode menu with anti-aliased DejaVu fonts (`tools/build_font.py`).
- **Save patch** (`ezflash2/savepatch.py`, routines in `loader/save_patch.s`): replaces the game's FLASH/EEPROM
  routines with ones that use the EZ-Flash II's SRAM; the save's position in SRAM is written into the game's
  code and updated when compacting moves the save.
- **Original carts** (`ezflash2/original.py`): an original is recognised before the EZ-Flash detection runs,
  because that detection writes to addresses that are an original cart's EEPROM range. The EEPROM answers a
  request only after the cartridge has been deselected, as between the GBA's two DMAs, so a request and its
  answer are two USB commands.

## Repository layout

- `ezflash2/` - the app: `gui.py` (window and jobs), `usbdev.py` (writer, sessions, bus commands), `firmware.py`
  (extract/upload), `cart.py` (EZ-Flash II detection, item list, SRAM), `addgame.py`, `remove.py`, `gaps.py`,
  `edit.py` (snapshots), `flash.py`, `savepatch.py`, `saves.py`, `own_loader.py`, `original.py`, `backup.py`,
  `contacts.py`, `updater.py` + `update_dialog.py`, `paths.py`, `settings_dialog.py`, `i18n.py` + `locale/`.
- `firmware/` - open writer firmware; `loader/` - GBA loader, free-gap stub and save-patch routines.
- `packaging/` - PyInstaller spec, Inno Setup script, Zadig settings, icons, Linux desktop file and udev rule.
- `tests/` - offline tests: `test_saves.py`, `test_updater.py` (no data needed); `test_gaps.py`, `test_remove.py`,
  `test_own_loader.py`, `test_savepatch.py` (take a cart image, `python tests/test_gaps.py cart.bin`);
  `test_save_patch_roms.py` (takes a folder of ROMs).
- `tools/` - build scripts (`build_loader.py`, `build_gap_stub.py`, `build_save_patch.py`, `build_font.py`,
  `make_icon.py`), the translation checker (`i18n_keys.py`), hardware tests (`fw_check.py`, `fw_write_test.py`)
  and the reverse-engineering helpers (`extract_fw.py`, `dis8051.py`, `pe_dis.py`, `gba_dis.py`…).

## Third-party material

- [Free EZ Tool](https://freezetool.sourceforge.net/) (J. Panczyk, GPLv2) was used to confirm the writer's protocol;
  none of its code or data is in this project.
- The Windows installer includes [Zadig](https://github.com/pbatard/libwdi) (GPLv3), unchanged.
- The loader's fonts are rasterised from DejaVu (Bitstream Vera licence).
- EZClient's own firmware and drivers are not distributed: the app extracts the firmware from your copy.

## License

[MIT](LICENSE), © 2026 Tinaut1986. The Windows installer also carries Zadig, and the app uses Qt for Python
and libusb, under their own licences: see [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md).
