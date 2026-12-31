# EZ-Flash II Writer

A modern replacement for **EZClient**, the software of the EZ-Flash II USB writer (EZ-Writer) for the Game Boy
Advance, whose 32-bit unsigned drivers no longer load on current systems. It runs on Windows, Linux and macOS,
writes games to the EZ-Flash II with a new GBA menu, and also reads and writes **original cartridges**: dump the
ROM, back up and restore the save.

![The app with a cart read, a game selected and its box art](docs/img/app-dark.png)

<details>
<summary>Light theme</summary>

![The same window in the light theme](docs/img/app-light.png)

</details>

## Contents

- [What you need](#what-you-need)
- [Which carts work](#which-carts-work)
- [What it does](#what-it-does)
- [The GBA menu](#the-gba-menu)
- [Install](#install)
- [Using it](#using-it)
- [Troubleshooting](#troubleshooting)
- [From source](#from-source)
- [How it works](#how-it-works)
- [Repository layout](#repository-layout)
- [Third-party material](#third-party-material) and [License](#license)

## What you need

- The **EZ-Flash II** cartridge and its **EZ-Writer** USB writer. Only one kind of cart has been tried for real:
  see [Which carts work](#which-carts-work).
- A PC with Windows 10/11 (64-bit), Linux (x86-64) or macOS. No Python needed for the packaged app.
- On Windows, the WinUSB driver for the writer: the installer puts it in place (see [Install](#install)).

EZClient itself is not needed. The project has its own open firmware for the writer; EZClient's original
firmware can still be used if you have a copy (Settings > Advanced).

## Which carts work

EZ-Flash carts were made with different flash chips. The author only has one kind; the others are written the way
EZClient does it, checked against EZClient itself in a simulator. The app says which one yours is.

| Cart | State |
|---|---|
| AMD-type pair, 256 Mbit (Power Star) | **Tested** on a real cart |
| AMD-type pair, 512 Mbit and 1 Gbit | Untested. The own loader only sees the first 32 MB: a longer list needs the EZLoader |
| Intel, Sharp, ST, AMD 128M+2M | Untested. Erase, write and read back work in the simulator |
| EON | Untested, and the least sure: only the commands sent were compared with EZClient's |
| EZ-Link | Not supported |

With an untested cart, reading and backups work as usual. Before the first write the app warns you and makes a full
backup; if the backup does not finish well, nothing is written. **Can it break the cart?** It should not: the app
only erases and writes the cart's contents, and uses no command that locks the chips for good. But nobody has tried
it on those carts, so it cannot be guaranteed, and a failed write can lose the games and saves.

**Have one of these? Please tell how it goes, also when it works**: *Help > Report how this cart works* copies the
log and opens the [report form](https://github.com/tinaut1986/ezflash2-writer/issues/new?template=cart-report.yml).

## What it does

**EZ-Flash II cartridge**

- Reads the cart when it goes in (or with **Read cart**) and shows its games: menu name, full name, code, size,
  position, and how full the cart is. The usage bar marks the selected game; clicking a part of it selects that
  game.
- **Add games**, one or several at once, also by dropping ROM files on the window. The *Add games* window shows
  each game, how it saves, its menu name (editable), where it will go and whether it fits:

  ![The Add games window with three games](docs/img/add-games.png)

  - Each ROM can take an **IPS, UPS or BPS patch** (translations, hacks). UPS and BPS are checked against the
    ROM they are made for; IPS has no such check.
  - Games that save with **FLASH or EEPROM** are adapted to save in the cart's battery SRAM, as EZClient did
    (FLASH, FLASH512, FLASH1M and EEPROM libraries; EEPROM_V111 is not supported).
- **Changes wait until you save them**: adding, removing, moving, renaming, replacing a game and importing a save
  only change the list on screen (pending rows are in italics, with what will change in their tooltip). A bar
  above the list counts them; **Undo** (Ctrl+Z) takes back the last one, **Discard** all of them, and **Save to
  cart** (Ctrl+S) writes them all at once: a snapshot of every block that changes (and the SRAM), then only those
  blocks, each verified, and the list and names read back. A cut save is offered for undoing as any other write.
  Before saving it says how the cart will end up (added, replaced, removed, moved, renamed, free space), not the
  steps taken; the steps are under *Show details*. **Compare** shows the cart as it is now under the list, with
  its own usage bar: each game in the same colour in both lists, and where it goes (or that it goes) in the
  tooltip; picking a game in one list picks it in the other, and the panel on the right shows it.
- **Remove a game**: its space becomes a free gap that the next game that fits will use. **Tools > Compact**
  moves the games together so the free space ends up at the end; their saves move with them.
- **Reorder, rename, replace**: drag a game (or a gap) to where you want it, or Ctrl+Up / Ctrl+Down; whatever
  does not change place is not rewritten. **Change > Rename** (or F2) sets its name in the GBA menu; **Change >
  Replace with another game** puts a game of the same size or smaller in its place (what is left becomes a free
  gap), keeping the save if you say so (offered when it is the same game).
- **Export / import a game's save** (`.sav`) from the row under the usage bar or the right-click menu.
  **Tools > Export all saves** writes every game's `.sav` and the whole SRAM at once.
- **Export a game's ROM**, and a **full backup** of the cart (32 MB and the 256 KiB of saves, read twice and
  compared).
- **Cartridge clock** (Tools > Cartridge clock): read the clock and set it to the PC's time. This also clears
  the "the internal battery has run dry" message games such as Pokémon Ruby, Sapphire and Emerald show.
- **Update the loader** (Tools, or right-click the *(loader)* row): writes the GBA menu that comes with this
  version of the app. It is also updated by itself whenever a game is added or removed.

**Original cartridges**

- Recognised from their header without writing anything to them.
- **Export ROM** (size detected, read twice and compared).
- **Export / import the save**: SRAM, EEPROM (512 B or 8 KiB, detected) and FLASH (64 or 128 KiB; Atmel chips
  are not supported yet). The cart's current save is copied before an import. Tested with Super Mario Advance
  (EEPROM) and Golden Sun (FLASH).
- **Cartridge clock** for originals that have one (Pokémon Ruby, Sapphire, Emerald…).

**Box art and game details** (optional, Settings > General)

From libretro's public databases (the No-Intro list and libretro-thumbnails, downloaded from GitHub and kept on
the PC): the full name and region in the list; box art, title screen, an in-game picture (click to enlarge),
genre, developer, year and players in a side panel; menu names and export file names from the real game name.
An original cart's dump is checked against No-Intro.

**Safety**

- Before any change, the blocks that will change (and the SRAM when it changes) are saved as a **snapshot**;
  **Tools > Restore snapshot** puts them back. The last 10 are kept (Settings > General). Every write is read
  back and verified. Optionally, a full backup is made before every change (Settings > Safety).
- **Tools > Restore full backup** puts a whole backup (games and saves) back: the cart is compared with it, a
  snapshot is kept of what will change, and only the 128 KiB blocks that differ are rewritten and verified.
- If a write is **cut** (the writer hangs or is unplugged, the app is closed), the app notices it the next time
  the cart is read and offers to put the cart back as it was before, from that write's snapshots. The open
  firmware puts a time limit on every wait for the flash, so a cart that does not answer does not hang it.
- A **contact test** runs before every read and write: a dirty cart or slot is reported instead of being written
  from the wrong address.

**App**

- Spanish, English, French, German, Italian and Portuguese, in Settings > General (on macOS: EZ-Flash II Writer >
  Settings…, Cmd+,). The first start uses the system's language, or English if the app does not have it.
- Dark and light themes, or the system's (followed live), with a choice of accent colour.
- Only one window runs at a time: two would fight over the writer, so starting it again brings the open window
  forward.
- The writer's state is always shown at the top: ready, not answering, or busy with another program.
- Updates itself on Windows and Linux (see [Install](#install)).

Not supported: Game Boy and Game Boy Color games. A GBA cartridge cannot switch the console into its GB mode,
so the EZ-Flash II never ran them natively, and neither EZClient nor its menu did.

## The GBA menu

The app replaces the cart's original menu (EZLoader) with its own, in the same space, so no game moves. A copy
of the original EZLoader is kept on the PC the first time. The original can still be used: Settings > Advanced.

![The GBA menu: the game list, the settings screen and the dark theme](docs/img/loader.png)

- The list hides free gaps. **Up/down** move, **left/right** jump a page, **A** starts the game.
- **SELECT** opens the settings:
  - **Date and time**: the cart's clock, for games that use it.
  - **Language**: Spanish, English, French, German, Italian or Portuguese. The app gives the menu its own
    language when it installs it.
  - **Theme**: light (readable on a GBA without a backlight) or dark (for backlit screens).
  - **Order**: A-Z by their menu names (the default), or as they are on the cart.

  The settings are kept in the last 4 KiB of the SRAM, which is why saves can use 252 of the 256 KiB. If the
  saves already reach that space, the menu still works but does not keep its settings.
- At start-up the menu warns when the SRAM looks like random data, as it does once the cart's battery has run
  out: saves would be lost when the console is switched off. The app gives the same warning when it reads the
  cart.

## Install

Download the package for your system from [Releases](https://github.com/tinaut1986/ezflash2-writer/releases).

- **Windows** (10/11, 64-bit): `EZFlash2Writer-X.Y.Z-win-x64-setup.exe`, installed for your user. The installer
  also installs the writer's WinUSB driver, the one step that asks for administrator rights (a few seconds), so
  the writer works the first time it is plugged in. The driver covers both of the writer's USB identities:
  `0547:2131` (just plugged in, no firmware) and `0548:1005` (after the app loads its firmware). If that step
  was skipped, **Install USB driver…** in the app does the same. Updates never ask again; uninstalling offers
  to remove the driver.
- **Windows, portable**: `EZFlash2Writer-X.Y.Z-win-x64-portable.zip`. Unzip it anywhere (a USB stick too) and
  run `EZFlash2Writer.exe`. Its `portable.txt` makes the app keep everything in that folder: `settings.ini`,
  `data\` and, unless another folder is chosen in Settings, `backups\` for snapshots and backups; nothing goes
  to the registry or the user profile. The USB driver is still installed for the whole PC: **Install USB
  driver…** in the app (once per PC, administrator rights), and `Remove USB driver.cmd` takes it away. To
  update (the app tells you when there is a new version), unzip it to a new folder and move `settings.ini`,
  `data\` and `backups\` into it; unzipping over the old folder can leave stale files in `_internal\`.
- **Linux** (x86-64): `EZFlash2Writer-X.Y.Z-linux-x86_64.AppImage`; `chmod +x` it and run it. To use the writer
  without root, install the udev rule once
  ([`packaging/linux/60-ezflash2-writer.rules`](packaging/linux/60-ezflash2-writer.rules)):
  `sudo cp 60-ezflash2-writer.rules /etc/udev/rules.d/ && sudo udevadm control --reload && sudo udevadm trigger`.
- **macOS**: `EZFlash2Writer-X.Y.Z-mac-arm64.dmg` (Apple Silicon) or `-mac-x64.dmg` (Intel). It is not signed: the
  first time, right-click the app > Open.

The Windows build is the one tested with the hardware. The Linux and macOS builds are made the same way but
have not been tried with the writer yet: reports are welcome.

**Updates** (Settings > Updates): the app checks GitHub at start-up and every 6 hours. With the Windows
installer and the AppImage it downloads the new version and installs it when you click *Restart and install*;
on macOS and in the portable copy it tells you and opens the release page. Beta versions are optional.

## Using it

1. Plug in the writer. The app loads its firmware (the device reconnects once) and shows *Writer ready*.
2. Insert a cartridge: the app notices it and reads it, and empties the list when it comes out (this can be
   turned off in Settings > General). **Read cart** reads it again by hand.
3. Select a game: the row under the usage bar shows what you can do with it (also on right-click).
   **Add games…** adds ROMs; **Tools** has the full backup, restoring a snapshot, compacting, exporting all
   saves, the cart's clock, updating the loader, the contact test and the snapshot folder.

Snapshots and backups go to `Documents/EZFlash2Writer` (Settings > General).

## Troubleshooting

| What you see | What to do |
|---|---|
| *No driver* (Windows) | **Install USB driver…** and accept the administrator prompt. If it fails, the message shows the end of `driver\ezdriver.log` in the app's folder. |
| *The writer is not answering* | Unplug it, wait a few seconds, plug it in again. |
| *No permission to use the writer* (Linux) | Install the udev rule (see [Install](#install)); the app shows the commands. |
| *The writer is busy* | Another program (or another copy of this app) holds it: close it. |
| The cart reads wrong or the contact test fails | Clean the cart's contacts with isopropyl alcohol and let them dry. Don't put liquid in the writer's slot: if it still fails, check that the slot's pins are straight and make full contact. |
| A game does not start from the GBA menu and the menu says *Did not open* | Read the cart in the app and use **Update the loader**; if it keeps happening, open an issue with the code it shows. |
| A save does not appear in the game | Check that the game's save type was adapted (the *Save* column when adding it) and that the save was imported into that game's row. |

Still stuck, or something else went wrong? Ask in the **#help** forum of the [Discord server](https://discord.gg/WHzTK4CCxG)
(shared with my other projects; pick the *EZ-Flash II Writer* tag) or [open an issue](https://github.com/tinaut1986/ezflash2-writer/issues/new).
The app's **Help** menu has both links.

## From source

Python 3.10 or later:

```
pip install -r requirements.txt
python -m ezflash2          (or: pythonw ezflash2_writer.pyw on Windows)
```

On Windows install WinUSB for `0547:2131` and `0548:1005` with [Zadig](https://zadig.akeo.ie/) (the button opens its
website when the app runs from source); on Linux, the udev rule above.

Tests: `pip install -r requirements-dev.txt`, then `python -m pytest tests`. They need no writer and no cart: the
carts they edit are made in memory (`tests/cartsim.py`), with flash that behaves like the real one. A few also
check real data when given it: `--cart cart.bin` (a full cart dump) and `--roms folder` (GBA ROMs). Missing
translations: `python tools/i18n_keys.py ezflash2/locale/en.json` (also one of the tests).

The GBA parts (devkitARM) and the writer firmware (SDCC) are built with their scripts; the results are
committed, so the app does not need either toolchain:

| Part | Build | Result |
|---|---|---|
| GBA menu | `python tools/build_loader.py` (texts: `tools/build_lang.py`, fonts: `tools/build_font.py`) | `ezflash2/own_loader.gba` |
| Save patch routines | `python tools/build_save_patch.py` | `ezflash2/save_patch.bin` |
| Free-gap stub | `python tools/build_gap_stub.py` | `ezflash2/gap_stub.bin` |
| Writer firmware | `python firmware/build.py` | `ezflash2/ezwriter_open.hex` |

`python tools/loader_preview.py out.gba` makes a test cart image to look at the menu in an emulator (mGBA).

### Building and releasing

`.github/workflows/build-release.yml`: pushing a `vX.Y.Z` tag runs the tests, builds the packages and publishes a
GitHub Release.

| Package | Built with |
|---|---|
| Windows installer | PyInstaller (`packaging/ezflash2.spec`) + Inno Setup (`packaging/installer.iss`), with libwdi's wdi-simple (`packaging/driver/`) |
| Windows portable ZIP | The same program folder, the driver script and `packaging/portable/` |
| Linux AppImage | PyInstaller + appimagetool (`packaging/linux/`) |
| macOS `.dmg` (arm64, x64) | PyInstaller (`.app`) + hdiutil |

A tag on `main` is a stable release; a tag on an unmerged `release/*` branch is a beta; a manual run only builds.
The version and channel are baked into the build (`ezflash2/_build.py`). Release notes:
`docs/release-notes/vX.Y.Z.md` (English) and `vX.Y.Z.es.md`, which the updater shows.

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
  FLASH saves (`35`).
- **EZ-Flash II detection** (`ezflash2/cart.py`): the flash chips are identified with the standard AMD
  autoselect command and put back in read mode with the AMD reset.
- **GBA menu** (`loader/`, devkitARM): a multiboot-style image that copies itself to EWRAM and draws a bitmap
  screen with anti-aliased DejaVu fonts into a hidden buffer; the drawing routines run from IWRAM as ARM code.
  It reads the cart's list the same way the EZLoader does and starts a game by pointing the cart's ROM and SRAM
  windows at it, then checks that the game is there before resetting into it.
- **Clock** (`ezflash2/rtc.py`, `loader/source/rtc.c`): the Seiko S-3511 on the cartridge's GPIO port
  (`0x080000C4`-`C8`), the same chip and port as in the games that have a clock.
- **Save patch** (`ezflash2/savepatch.py`, routines in `loader/save_patch.s`): replaces the game's FLASH/EEPROM
  routines with ones that use the EZ-Flash II's SRAM; the save's position in SRAM is written into the game's
  code and updated when compacting moves the save.
- **Original carts** (`ezflash2/original.py`): an original is recognised before the EZ-Flash detection runs,
  because that detection writes to addresses that are an original cart's EEPROM range. The EEPROM answers a
  request only after the cartridge has been deselected, as between the GBA's two DMAs, so a request and its
  answer are two USB commands.

## Repository layout

- `ezflash2/` - the app:
  - window and jobs: `gui.py`, `add_dialog.py`, `clock_dialog.py`, `info_panel.py`, `settings_dialog.py`,
    `about_dialog.py`, `update_dialog.py`, `theme.py`;
  - writer and cart: `usbdev.py` (writer, sessions, bus commands), `firmware.py` (extract/upload), `cart.py`
    (detection, item list, SRAM), `flash.py`, `contacts.py`, `rtc.py`, `original.py`;
  - editing the cart: `addgame.py`, `remove.py`, `gaps.py`, `reorder.py`, `draft.py` (pending changes), `save.py` (writing them),
    `edit.py` (snapshots), `savepatch.py`, `saves.py`,
    `own_loader.py`, `backup.py`, `rompatch.py`;
  - the rest: `gamedb.py` (libretro), `updater.py`, `paths.py`, `i18n.py` + `locale/`.
- `firmware/` - open writer firmware; `loader/` - GBA menu, free-gap stub and save-patch routines.
- `packaging/` - PyInstaller spec, Inno Setup script, the Windows driver script and the wdi-simple build
  (`driver/`), the portable ZIP's extra files (`portable/`), icons, Linux desktop file and udev rule.
- `tests/` - pytest, offline (`python -m pytest tests`; `.github/workflows/tests.yml` runs them on every push):
  `test_cart_edits.py` (adding, removing, gaps, compaction, snapshots, own loader on a made-up cart from
  `cartsim.py`), `test_reorder.py`, `test_draft.py`, `test_journal.py`, `test_saves.py`, `test_updater.py`, `test_rompatch.py`, `test_i18n.py`; with real data only:
  `test_gaps.py`, `test_remove.py`, `test_own_loader.py`, `test_savepatch.py` (`--cart cart.bin`) and
  `test_save_patch_roms.py` (`--roms folder`).
- `tools/` - build scripts (`build_loader.py`, `build_lang.py`, `build_font.py`, `build_gap_stub.py`,
  `build_save_patch.py`, `make_icon.py`), `loader_preview.py`, the translation checker (`i18n_keys.py`), hardware
  tests (`fw_check.py`, `fw_write_test.py`) and the reverse-engineering helpers (`extract_fw.py`, `dis8051.py`,
  `pe_dis.py`, `gba_dis.py`…).
- `docs/` - the writer's protocol, notes on the EZLoader, release notes and the README's pictures.

## Third-party material

- [Free EZ Tool](https://freezetool.sourceforge.net/) (J. Panczyk, GPLv2) was used to confirm the writer's protocol;
  none of its code or data is in this project.
- The Windows installer includes wdi-simple from [libwdi](https://github.com/pbatard/libwdi) (LGPLv3), built from
  its source with WinUSB only (`packaging/driver/build_wdi_simple.ps1`), and the WinUSB co-installers from
  Microsoft's WDK 8.0 redistributable components that libwdi embeds.
- The GBA menu's fonts are rasterised from DejaVu (Bitstream Vera licence).
- Box art and game details are downloaded at run time from libretro's databases and libretro-thumbnails; none
  are in this repository. The pictures in this README show them as the app does.
- EZClient's own firmware and drivers are not distributed: the app extracts the firmware from your copy.

Game Boy Advance is a trademark of Nintendo. This project is not affiliated with Nintendo or with EZ-Flash.

## License

[MIT](LICENSE), © 2026 Tinaut1986. The Windows installer also carries libwdi's wdi-simple, and the app uses Qt for
Python and libusb, under their own licences: see [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md).
