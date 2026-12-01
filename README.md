# ezflash2-writer

A modern Windows 10/11 (64-bit) replacement for the EZ-Flash II USB writer software (EZClient v3.26),
whose 32-bit unsigned drivers do not load on current Windows.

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
- `ezw.py` (writer), `ezcart.py` (EZ-Flash II: detect, pages, item list) - library.
- `tools/ez_probe.py`, `tools/ez_dump.py` - EZ-Flash detect/header check and full dump + per-item split.
- `data/freezetool_blocks.json` - EZClient command blocks captured by Free EZ Tool (GPLv2).
- `docs/protocol.md` - the USB protocol as far as it is known.

## Plan

1. Firmware upload from Windows 11 with WinUSB (Zadig) + libusb.
2. Find the writer's protocol (disassemble the 8051 firmware and `EZClient.exe`, or capture USB in an XP VM).
3. Full dump of the cart (the loader/menu lives in flash) before writing anything.
4. Own writer tool, then the extra features.
