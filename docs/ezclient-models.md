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
