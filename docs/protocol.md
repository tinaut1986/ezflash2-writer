# EZ-Writer USB protocol (EZ-Flash II, firmware from ezwinit.sys / EZClient v3.26)

Status: worked out from static analysis (8051 firmware + EZClient.exe). Confirmed on hardware (2026-12-01):
sessions (0x05/0x06) and ROM reads (0x01), chained at ~187 KiB/s, on a Super Mario Advance (AMAE01) cart.

## Transport

Warm device `0548:1005`, interface 0, 64-byte bulk endpoints. EZClient opens `\\.\Ezw-0` and uses the
classic Cypress `ezusb.sys` IOCTLs: `0x222051` = bulk write to a pipe, `0x22204E` = bulk read from a pipe.
Pipe numbers from EZClient (`0x4228B0`), mapped to endpoints:

| Pipe | Endpoint | Use |
|---|---|---|
| 3 | `0x04` OUT | command packets (first byte = command) |
| 8 | `0x82` IN | bulk data from the cart (ROM / SRAM reads) |
| 1 | `0x02` OUT | bulk data to the cart (writes) |
| 10 | `0x84` IN | short replies (`0x1A` halfword read), 64 bytes |

The firmware pairs EP2 IN/OUT and EP4 IN/OUT (`USBPAIR = 0x1B`, double buffering). EZClient waits 5 ms
(`Sleep(5)`) between a command and the bulk transfer that follows it.

## Cart bus (firmware side)

The 8051 bit-bangs the GBA cart bus:

- `OUTA` / `OUTB`: AD0-7 / AD8-15 (multiplexed address low 16 bits / data), read back through `PINSA` / `PINSB`.
- `OUTC` control byte, idle `0x9F`: bit0 = /WR, bit1 = /RD, bit2 = /CS (ROM), bit4 = bus buffer direction,
  bit5 = strobe that latches `OUTA` as A16-A23. `0xB7`/`0xB5` = SRAM (/CS2) cycles.
- Addresses in commands are **halfword** addresses: GBA address = `0x08000000 + 2 * addr`.
- ROM reads use the cart's auto-increment: one address phase, then /RD pulses.

## Commands (EP 0x04 OUT, byte 0 = command)

Command handler table at firmware `0x0736` (Keil switch). Host helpers in EZClient in brackets.

| Cmd | Packet | Effect |
|---|---|---|
| `0x01` | `01 a0 a1 a2` | ROM read: set address, then each 64-byte packet on EP 0x82 is the next 32 halfwords (EP2 IN ISR keeps refilling). [`0x422230`] |
| `0x02` | `02 a0 a1 a2 sub x` | Flash programming modes (`sub` = 0x65/0x66/0x67/0x68/0x69); uses Intel-style status `0x70`, waits for bit 7. **Writes flash.** |
| `0x03` | `03 lo hi` | SRAM read stream on EP 0x82 (byte-wide). [`0x4223A0`] |
| `0x04` | `04 lo hi` | SRAM write; data on EP 0x02. [`0x422400`] |
| `0x05` | `05` | Open session (ref-counted): sets a flag so the main loop stops idling the bus (`OUTC = 0x5F`), `OUTC = 0x9F`. **Needed for chained reads**: without it every packet after the first starts with `FFFF` and comes from a random address. [`0x4225B0`] |
| `0x06` | `06` | Close session: on the last one, `OUTC = 0x6F` and the flag is cleared. |
| `0x14` | `14` | Arms EP6 IN with 64 bytes (unused by the host as far as seen). |
| `0x19` | `19 a0 a1 a2 d0 d1` | Single halfword write to the cart bus. [`0x422460`] |
| `0x1A` | `1A a0 a1 a2` | Single halfword read; reply on EP 0x84. [`0x4224B0`] |
| `0x1F` | `1F` | Arms EP4 IN (reply packet). |
| `0x20`, `0x21` | ? | not yet looked at |

## EZ-Flash II register access (built from `0x19` writes)

Every cart register write is wrapped in the same unlock sequence (GBA addresses):

```
0x09FE0000 = 0xD2FF
0x08000000 = 0x15FF
0x08020000 = 0xD2FF
0x08040000 = 0x15FF
<register> = <value>
0x09FC0000 = 0x15FF
```

Registers seen in EZClient's device class (vtable at `0x45C78C`):

| GBA address | Values / use |
|---|---|
| `0x09C40000` | `0x15FF` / `0xD2FF` (vtable +0x3C / +0x40); also `0x51FF`, `0x2DFF` during detection |
| `0x09C00000` | parameter (vtable +0x44) |
| `0x09880000` | parameter (vtable +0x48), probably the ROM page (1 Gbit = 4 x 32 MB) |
| `0x09400000` | `0x667A` during detection |

vtable +0x1C writes `0xFF` (Intel read array) then `0xF0` (AMD reset) to halfword addresses 0-3: puts the
flash back in read mode.

Backup path (`0x416B80`): page select (+0x48), +0x3C, flash reset (+0x1C), +0x40, then `0x01` reads in
0x8000-byte chunks; it checks a magic `EDCX` (`0x58434445`) in the loader area.

## Confirmed on the owner's EZ-Flash II (2026-12-01)

- Detection + setup = Free EZ Tool's capture of EZClient (`ezcart.EZCart.open`): reply words 14-17 of the
  detect block are `1222 0022 1222 0022` when the cart is present.
- The loader list: each item has a GBA header; size in 32 KiB blocks at `0xB8` (LE16), `0xBE` = `0xCE`
  (more items follow) or `0xCF` (last item). Items are stored trimmed.
- Card content: EZLoader (96 KiB), FF6 Advance BZ6P (trimmed), Pokemon Leaf Green BPGS (trimmed); the rest of
  the 32 MB is old data, not erased.
- Writing `page * 0x400` to `0x09880000` changes nothing (all 4 "pages" show the EZLoader) and the first
  32 MB do not mirror at 4/8/16 MB: this cart is most likely 256 Mbit (32 MB), so page 0 is the whole cart.
- Contact quality matters: dirty edge contacts gave non-repeatable reads on every AD line; isopropyl alcohol fixed it.
  Always compare two passes.

## Still open

- Exact meaning of `0x09C40000` / `0x09C00000`; paging on a real 1 Gbit cart.
- What the cb3 block (halfwords 0x52-0x54, 0x62/0x64) talks to (CPLD or RTC).
- Commands 0x20, 0x21 and the 0x02 sub-modes in detail (only needed for writing).
- Confirm SRAM, register writes and the EZ-Flash itself on hardware (so far only a plain retail cart was read).
