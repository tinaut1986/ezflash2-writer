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
| `0x02` | `02 00 lo hi sub` | Flash programming modes; `0x66` = AMD write-buffer programming (used for this cart), others are for other flash types (`0x65`/`0x69` use Intel status `0x70`). Data follows on EP 0x02. **Writes flash.** |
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

- **Sequential reads wrap every 128 KiB on the EZ-Flash II**: its address counter only increments A1-A16.
  A 1 MiB read returns the first 128 KiB eight times. Every 128 KiB window needs its own `0x01` address
  phase (`EZCart.read` does this). Retail carts count across the boundary, so a retail dump can look fine.
  Two identical passes do not catch this; backups now also compare 256 independent 64-byte reads.

- Detection (`cart.EZCart.open`, since 2026-12-02 our own sequence): page 0 (`0x09880000` register), flash
  commands on (`0x09C40000 = 0x15FF`), then AMD autoselect on each chip (`AA`@`0xAAA`, `55`@`0x554`, `90`@`0xAAA`
  for the even chip; `0xAAB`/`0x555` for the odd one) and read the device-ID words: halfwords `0x1C`/`0x1E` and
  `0x1D`/`0x1F` read `0x2212 0x2200 0x2212 0x2200` on an EZ-Flash II; `F0` back to reading. EZClient sends a
  longer block that also probes other chip types, and a 281-command block to halfwords `0x52`-`0x54`; neither
  is needed: detection, reads, erases and programs work without them (checked on hardware 2026-12-02, also
  after unplugging the writer).
- The loader list: each item has a GBA header; size in 32 KiB blocks at `0xB8` (LE16), `0xBE` = `0xCE`
  (more items follow) or `0xCF` (last item). Items are stored trimmed.
- Card content: EZLoader (96 KiB), FF6 Advance BZ6P (trimmed), Pokemon Leaf Green BPGS (trimmed); the rest of
  the 32 MB is old data, not erased.
- Writing `page * 0x400` to `0x09880000` changes nothing (all 4 "pages" show the EZLoader) and the first
  32 MB do not mirror at 4/8/16 MB: this cart is most likely 256 Mbit (32 MB), so page 0 is the whole cart.
- Contact quality matters: dirty edge contacts gave non-repeatable reads on every AD line; isopropyl alcohol fixed it.
  Always compare two passes.

## Writing (confirmed on hardware 2026-12-01; now tools/fw_write_test.py)

First test, in the free block `0xC6` (0x18C0000): erase 0.61 s per 128 KiB, 32 KiB programmed and read
back identical in under a second, the rest of the cart unchanged.

Sources: the original firmware (`0x037B` / `0x114A` / `0x14E6`) and EZClient; Free EZ Tool's notes on
EZClient's USB traffic were used to confirm them.

The flash is AMD command set (MirrorBit style, write buffer). Commands go to halfword addresses `0xAAA`/`0x554`
and `0xAAB`/`0x555` (the two chips), data in the low byte. Inside a session (0x05), with `0x09C40000 = 0x15FF`
and an AMD reset sent first (`cart.EZCart.amd_reset`: `AA`, `55`, `F0` with the unlock cycles, to each chip).

**Erase** (per 128 KiB block `i`, halfword address `i << 16`):

```
cb7: AAA=AA 554=55 AAA=80 AAA=AA 554=55 ; then (i<<16)+0 = 0x30
cb8: AAB=AA 555=55 AAB=80 AAB=AA 555=55 ; then (i<<16)+1 = 0x30
poll 0x1A at (i<<16) every 100 ms until FFFF, then read (i<<16)+0/+1 again
```

**Program** 32 KiB at byte offset `o` (32 KiB aligned): command `02 00 lo hi 66` on EP 0x04 where
`(hi << 16 | lo << 8)` is the halfword address (`o / 2`), then 0x8000 bytes on EP 0x02. Firmware mode 0x66,
per 64-byte packet: wait ready (toggle poll, `0x114A`), unlock (`0x14E6`), `0x25` (write to buffer),
count `0x0F`, 32 halfwords, `0x29` (program buffer). Send an AMD reset before each 32 KiB block.

**Loader list** (fields in each item's GBA header, found in the owner's backup):

| Offset | Meaning | EZLoader | FF6 Advance | Pokemon LG |
|---|---|---|---|---|
| `0xB4` | `0x80` on the loader, `0x00` on games | 80 | 00 | 00 |
| `0xB5` | always `0xC0` | C0 | C0 | C0 |
| `0xB8-B9` | size in 32 KiB blocks | 3 | 0x13E | 0x1D7 |
| `0xBA-BB` | save size in 4 KiB units | 0 | 8 (32 KiB) | 0x20 (128 KiB) |
| `0xBC` | save type (guess: 1 SRAM, 3 Flash 1M) | 0 | 1 | 3 |
| `0xBD` | header checksum, recomputed | | | |
| `0xBE` | `0xCE` more items follow, `0xCF` last | CE | CE | CF |
| `0xBF` | `0x1B` loader, `0x00` games | 1B | 00 | 00 |

Menu names live in the loader's second 32 KiB block at `0x7A00` (cart `0xFA00`): records `18 len name`
("FF6ADVANCE", "Pokemon Verde Hoja"), `FF` after the last one. EZClient also writes the save area
(command 0x04, SRAM) when it rewrites the cart: never do that without backing up the SRAM first.

The EZLoader also has a **password table** (pointer at loader `0x7308 + 0x14`, magic `0xAB3D4562` at `+0x10`;
`0x15BF0` on this cart): 8 bytes per game (games counted from 0, the loader excluded). All zero = no password;
an entry left `FF` makes the EZLoader ask for a password when the game is started.

Appending a game only needs: erase fresh blocks after the last item, program the game with its header
fields set, then turn the previous item's `0xBE` from `CF` to `CE` (only clears bit 0, no erase) and add
its name record in the `FF` area at `0xFA00+` and zero its password entry (also only clears bits).

## Open firmware (`firmware/ezwriter.c`)

Same VID:PID, endpoints and commands as above; product string `EZ-Writer open firmware` (bcdDevice = version),
which is how the app tells the two apart. Cart bus sequences are the original's, value for value.

Checked on hardware (2026-12-01, version 1.1, `tools/fw_write_test.py` and a full app backup): a 32 MB
backup identical to the original firmware's dump; erase of 2 blocks with one `0x32` (1.0 s); program 111 KiB/s
including a multi-packet program that does not start on a 32 KiB boundary (hung the original); SRAM write;
full cart and SRAM identical to the backup afterwards. Reads run at ~195 KiB/s (32 MiB in 168 s), about the
same as the original: the 8051 read loop is the limit.

Behaviour changes:

- USB is polled in the main loop (no interrupts); EP2 IN, then EP2 OUT, then EP4 OUT, so a command never
  overtakes queued data. Long jobs run one step per pass, so control requests are always answered.
- OUT endpoints are polled through their busy bit, not the IRQ bit: with paired buffers a packet that arrives
  while the previous one is handled loses its IRQ (version 1.0 left the last packet of a transfer behind).
- `0x01` (and `0x31`) send the address again at each 128 KiB boundary: one read can cross windows.
- Mode `0x66` polls the flash at the address it just programmed (the original polled the next one) and gives
  up after ~2 s (counted, see `0x30`) instead of hanging. Only sub-mode `0x66` of `0x02` is implemented.
- Outside a session the bus is parked (`OUTC = 0x5F`) only when nothing is running.

New commands:

| Cmd | Packet | Effect |
|---|---|---|
| `0x30` | `30` | Status on EP 0x84: `EZOF`, major, minor, flash timeouts, busy bits (1 erasing, 2 programming, 4 streaming), sessions, erase status/done/failed block. |
| `0x31` | `31 a0 a1 a2 n0 n1` | ROM read of exactly n 64-byte packets on EP 0x82, both buffers kept full, no session needed, nothing left armed afterwards. |
| `0x32` | `32 blk cnt` | Erase `cnt` 128 KiB blocks from `blk` (sequences cb7/cb8, done when both chips read FFFF, ~15 s limit per block). Runs in the background; reply `ER status done failed` on EP 0x84. Other commands wait until it ends, except `0x30`. Needs write mode (`0x09C40000 = 0x15FF`) first, as before. |
| `0x33` | `33 lo hi n0 n1` | SRAM read of n packets on EP 0x82. |
| `0x34` | `34 a0 a1 a2 no ni bits…` | (1.3) Serial EEPROM of an original cart: one address phase at halfword a (0xFFFF80 reaches the EEPROM on carts of up to 16 and of 32 MB), then `no` write cycles with one bit each on D0 and `ni` read cycles, /CS low throughout. Reply on EP 0x84: `EE`, ni, the bits read (MSB first). The EEPROM answers a request only after /CS has gone high, as between the GBA's two DMAs: send the request (`11`/`10` + address + data + `0`) in one command and read the 68 answer bits (or the ready bit after a write) in the next. |
| `0x35` | `35 lo hi` | (1.4) FLASH save chip of an original cart: the bytes that follow on EP 0x02 are programmed from /CS2 address hi:lo (`AA`@5555, `55`@2AAA, `A0`@5555, data, then read back until it matches; FF bytes are skipped, so erase the chip first). Status byte 12 counts bytes that did not program. |

## Still open

- Exact meaning of `0x09C40000` / `0x09C00000`.
- Bigger carts (issue #13). The size is found by reading only (`cart.count_pages`): some spots of page 0 are
  compared with pages 1 and 2 through the page register; a 256 Mbit cart shows page 0 again on every page
  (seen on the owner's cart). Reading and backing up a whole 512 Mbit / 1 Gbit cart selects the pages as
  EZClient's backup path does. Writing past 32 MiB moves the page window first (`flash.Flasher._window`), as
  described below, and puts page 0 back after each block (`flash.back_to_page_0`); a write past the cart's
  size is refused (on a smaller cart the page register would wrap round to page 0). The own loader's menu only
  reaches the first 32 MiB (`own_loader.SEES`), so a list that goes further keeps the EZLoader.
  Not tried on a real 512 Mbit / 1 Gbit cart.
  EZClient v3.26's write path past 32 MiB, read from its code (class with vtable 0x45C814, game-write loop
  around 0x4182ED-0x419990, window state in `[obj+0x355c]`), when the cart is bigger than 32 MiB:
  - Before each 32 KiB chunk it works out the window as `(offset >> 15) & 0x1FC00`, i.e. `page * 0x400`
    (0, 0x400, 0x800, 0xC00 on 1 Gbit). If that differs from the current one: +0x40 (`0x09C40000 = 0xD2FF`),
    +0x48 (page register `0x09880000` = window), +0x3C (`0x09C40000 = 0x15FF`), +0x1C (AMD reset). This is
    the same sequence as `cart.select_page`, which already reads every page.
  - Erase (+0x30) and program (+0x24) then get the full cart offset; the address sent is
    `(offset >> 1) & 0xFFFFFF` and the erase block `(offset >> 17) & 0xFE`, so the high bits drop out and
    the write lands at the same place inside the selected page. Our commands do the same with a block in
    0-255 and a 24-bit address.
  - After writing it puts window 0 back (0x41936D, 0x4198EF), as the list rewrite at 0x4062F0 does.
  So writing past 32 MiB looks like: `select_page(off // PAGE)`, write mode, then erase/program at
  `off % PAGE`. That is what the app does now; not tried on hardware yet.
- What EZClient's 281-command block to halfwords 0x52-0x54 / 0x62-0x64 talks to (CPLD or RTC); the app does
  not need it.
- Commands 0x20, 0x21; the save area (SRAM) layout and how the loader backs saves up.
- Confirm SRAM, register writes and the EZ-Flash itself on hardware (so far only a plain retail cart was read).
