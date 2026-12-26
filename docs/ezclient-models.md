# EZClient 3.26: cart models (work in progress)

Goal: support every EZ-Flash model EZClient supports, worked out and tested against a simulated writer and cart
(`ezsim`: the original EZClient runs with a stand-in `zlib.dll` that sends its driver calls to a Python
simulator), so no hardware is needed until a final check.

## How EZClient decides

1. `0x423830` reads a 32-bit "flash ID" (on an `Ezw-0` writer it skips the board register probe at halfwords
   `0x64`/`0x62` and goes straight to the chip probes; the probe order is recorded in
   `ezflash2/cart.py: EZCLIENT_ID_STEPS`).
2. `0x414860` switches on that value, builds a device class (its constructor names the flash command set)
   and shows the model name.

| ID value | Device class (constructor) | Model names shown |
|---|---|---|
| `0x01010C0C` | `0x424810` | EZ1 128M |
| `0x00001212` | `0x424810` + board register `0x62` (bits 3-7) | EZ2 256M / EZ2 512M / EZ1 256M |
| `0x01880188` | `0x4219D0` | EZLink 256M |
| `0x17178989` (Intel 28F640J3) | `0x424C60` | EZ1 128M |
| `0x18188989`, `0x19198989` (Intel 28F128J3 / 28F256J3) | `0x424C60` | EZ1 512M / EZ1 256M_W / EZ1 256M |
| `0x1C201C20` | `0x427100` / `0x4266A0` | EZ1 128M (and more, `0x4159EB`) |
| `0x1C211C21`, `0x1C391C39` | `0x425BB0` | EZ2 256 / EZ2 128 / EZ1 128 (board probe `0x09400000 = 0x667A`, `0x09C40000 = 0x51FF/0x2DFF`, halfword `0x62`) |
| `0x1C211C20`, `0x1C2A1CB8`, `0x1C2B1C2B`, `0x1C2B1CB8..B9`, `0x1CB91C2B..B9` | `0x4266A0` | EZ2 1G / EZ2 512 / EZ1 512 / EZ1 256 / EZ2 256 |
| `0x1C2A1C2A` | `0x427100` | EZ2 256M |
| `0x201C1C20` | `0x421300` | ? |
| `0x2A1C2A1C` | `0x421300` | EZ1 256M |
| `0x22B92200` | `0x4277F0` | EZ2 128M+2M |
| `0x88018801` | `0x425100` | EZ2 256M / EZ2 512M |
| `0x89001024` | ? (`0x416055`) | ? |

Manufacturer bytes seen: `0x89` Intel, `0x1C` EON, `0x20` ST, `0x01` AMD/Spansion, `0x22` (the owner's
cart: AMD command set, device words `0x2212 0x2200`).

To do: finish `0x423830` (all ID paths and how each value is built), name each class's command set (erase,
program, status polling) from its vtable, model each family in the simulator, record EZClient doing
read / erase / program / saves on each, then implement and compare.

## Emulator (tools/ezsim/ezemu.py)

EZClient's own code runs in unicorn (x86) with every import stubbed and DeviceIoControl wired to the simulated
writer: no window, no driver, no hardware. `tools/ezsim/idtest.py` runs the identification (0x423830) on each
simulated family: amd -> 0x1212, intel128 -> 0x18188989, intel64 -> 0x17178989 (matches the switch above).

Device class interface (vtable slots, from the classes' overrides): +0x1C flash reset, +0x20 program
(address, data, length: sends command 0x02 with the class's sub-mode, then the data in bulk; the writer firmware
does the actual programming), +0x24 wrapper of +0x20, +0x2C erase block, +0x30 wrapper of +0x2C, +0x38 read the
chip IDs, +0x54 command with a reply on pipe 0x0C. Base vtable 0x45C78C; overrides per class:

| Class (ctor) | vtable | Overridden slots |
|---|---|---|
| 0x424810 | 0x45C814 | 1C 20 24 2C 30 38 54 (the owner's AMD cart) |
| 0x4219D0 | 0x45C71C | 04 08 1C 20 24 2C 30 34 38 3C 40 44 48 50 5C |
| 0x424C60 | 0x45C884 | 08 14 1C 20 24 28 2C 30 38 50 54 58 (Intel) |
| 0x421300 | 0x45C6AC | 1C 20 24 28 2C 30 38 3C 40 44 48 58 |
| 0x4277F0 | 0x45CAB4 | 1C 20 24 2C 30 38 54 |
| 0x425100 | 0x45C8F4 | 08 14 1C 20 24 28 2C 30 38 50 54 58 |
| 0x427100 | 0x45CA44 | EON (0x1C201C20, 0x1C2A1C2A) |
| 0x4266A0 | 0x45C9D4 | EON (the other EON IDs) |
| 0x425BB0 | 0x45C964 | EON (0x1C211C21, 0x1C391C39) |

## Support in the app (2026-12-19)

| Family | Driver (ezflash2/drivers.py) | Firmware mode | Erase unit | Program unit |
|---|---|---|---|---|
| AMD pair (the owner's) | flash.Flasher's own path (`AMD` driver kept for the tests) | 0x66 | 128 KiB | 64 B |
| EZ2 128M+2M | `AMD1` | 0x68 | 256 KiB (4 x 64 KiB); past 16 MiB the whole upper chip | 64 B |
| Intel J3 | `Intel` | 0x65 | 256 KiB | 64 B |
| Sharp | `Sharp` | 0x67 | 256 KiB; last 256 KiB in 8 parameter blocks | 64 B |
| ST | `ST` | 0x69 + 0x5A | as Sharp | 1 KiB page |
| EON | `EON`, `EON20`, `EON21` | 0x69 | 256 KiB; boot sectors in 8 steps at the chip ends | 32 KiB (dealt out in quarters, one per chip) |
| EZLink | - | 1D/1E/0F commands | not supported | |

Only the 256 Mbit AMD pair has been tried on a real cart. The app marks the others as untested and makes a full
backup before the first write (ezflash2/support.py: add a type to TESTED once a user confirms it).

How it is checked, all without hardware:

- tests/test_chips.py: `chips.identify` makes EZClient's identification reads and writes and gets its IDs.
- tests/test_drivers.py: each driver sends EZClient's recorded traffic (tools/ezsim/hostrec.py) for reset,
  every 256 KiB erase unit of a 64 MiB range and programs at several offsets.
- tests/test_fw_golden.py (EZSIM=1): our firmware's cart writes equal the original firmware's for every family.
- tests/test_e2e_families.py (EZSIM=1): the app's own code, our firmware in the 8051 emulator and a simulated
  cart: detect, erase, program, verify and rewrite next to kept data, for every family but EON and EZLink.

EON: the traffic is EZClient's, but where the board puts the data is not known (EZClient deals each 32 KiB out
in quarters to chips at halfword bits 12-13, and its page mode steps 0x80 halfwords per 1 KiB page), so the
simulator cannot check the read-back.
