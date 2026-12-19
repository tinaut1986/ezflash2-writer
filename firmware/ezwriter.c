/*
 * Open firmware for the EZ-Writer (EZ-Flash II USB writer): Anchor/Cypress AN2131 (EZ-USB).
 *
 * Drop-in replacement for the firmware inside EZClient's ezwinit.sys: same VID:PID once loaded
 * (0548:1005), same endpoints and the same command packets (docs/protocol.md). The cart bus is
 * driven with the same OUTC sequences, so cart-side timing is never shorter than the original's.
 *
 * Nothing waits in a busy loop that USB cannot interrupt: the main loop serves the control
 * endpoint every pass, and long jobs (streams, erases, programming) advance one step per pass.
 *
 * Compared with the original:
 *   - Reads (0x01 and 0x31) send the address again at every 128 KiB boundary: on the EZ-Flash II
 *     the counter only increments A1-A16, so one read can now cross windows.
 *   - Programming (0x02 sub-mode 0x66) waits for the previous write buffer at the address it was
 *     programmed to (the original polled the next address, which can read array data while the
 *     chip is still busy), and the wait has a deadline instead of hanging the writer.
 *   - The bus is only parked (OUTC = 0x5F) outside sessions when nothing is running, so a read
 *     stream no longer needs a session around it.
 *   - Command 0x02 has the original's sub-modes 0x65 (Intel J3), 0x66 (AMD buffer), 0x67 (word program
 *     on 4 chips), 0x68 (one AMD chip) and 0x69 (1 KiB pages on 4 chips), with deadlines on every wait.
 *
 * New commands (replies are 64-byte packets on EP 0x84 unless said otherwise):
 *   30                    status: "EZOF", major, minor, flash timeouts, busy flags, erase result
 *   31 a0 a1 a2 n0 n1     ROM read of n 64-byte packets on EP 0x82, double buffered, no leftovers
 *   32 blk cnt            erase cnt 128 KiB blocks from block blk (both chips); runs in the
 *                         background and replies "ER", status, blocks done, failed block when done
 *   33 lo hi n0 n1        SRAM read of n 64-byte packets on EP 0x82
 *   34 a0 a1 a2 no ni b.. serial EEPROM of an original cart: one address phase at halfword a, then,
 *                         with /CS held low, `no` write cycles carrying one bit each on D0 (bits
 *                         from b.., most significant first) and `ni` read cycles; replies "EE", ni,
 *                         then the bits read from D0, packed most significant first
 *   35 lo hi              FLASH save chip of an original cart: program the bytes that follow on
 *                         EP 0x02 from /CS2 address hi:lo (AA 55 A0 data per byte, then wait until
 *                         the byte reads back; FF bytes are skipped: the chip must be erased first).
 *                         Status byte 12 counts bytes that did not program (it stops at 255).
 *
 * Build: python firmware/build.py (SDCC). Code must stay below 0x1B40 (AN2131 program RAM).
 */
#include <stdint.h>

#define FW_MAJOR 1
#define FW_MINOR 5
#ifndef RENUM_MS
#define RENUM_MS 1500               /* disconnected time at start-up (shorter for the simulator) */
#endif

/* ---- 8051 / EZ-USB special function registers ------------------------------------------ */
__sfr __at(0x86) DPS;
__sfr __at(0x87) PCON;
__sfr __at(0x89) TMOD;
__sfr __at(0x8A) TL0;
__sfr __at(0x8C) TH0;
__sfr __at(0x8E) CKCON;
__sfr __at(0x91) EXIF;
__sfr __at(0xD8) EICON;
__sbit __at(0x8C) TR0;
__sbit __at(0x8D) TF0;
__sbit __at(0xAF) EA;

/* ---- EZ-USB registers in external data space ------------------------------------------- */
#define XREG(name, addr) volatile __xdata __at(addr) uint8_t name
volatile __xdata __at(0x7CC0) uint8_t OUT4BUF[64];
volatile __xdata __at(0x7D00) uint8_t IN4BUF[64];
volatile __xdata __at(0x7DC0) uint8_t OUT2BUF[64];
volatile __xdata __at(0x7E00) uint8_t IN2BUF[64];
volatile __xdata __at(0x7F00) uint8_t IN0BUF[64];
volatile __xdata __at(0x7FE8) uint8_t SETUPDAT[8];
XREG(PORTACFG, 0x7F93);
XREG(PORTBCFG, 0x7F94);
XREG(PORTCCFG, 0x7F95);
XREG(OUTA, 0x7F96);
XREG(OUTB, 0x7F97);
XREG(OUTC, 0x7F98);
XREG(PINSA, 0x7F99);
XREG(PINSB, 0x7F9A);
XREG(OEA, 0x7F9C);
XREG(OEB, 0x7F9D);
XREG(OEC, 0x7F9E);
XREG(IN07IRQ, 0x7FA9);
XREG(OUT07IRQ, 0x7FAA);
XREG(USBIRQ, 0x7FAB);
XREG(EP0CS, 0x7FB4);
XREG(IN0BC, 0x7FB5);
XREG(IN2CS, 0x7FB8);
XREG(IN2BC, 0x7FB9);
XREG(IN3CS, 0x7FBA);
XREG(IN4CS, 0x7FBC);
XREG(IN4BC, 0x7FBD);
XREG(IN5CS, 0x7FBE);
XREG(IN6BC, 0x7FC1);
XREG(OUT2CS, 0x7FC8);
XREG(OUT2BC, 0x7FC9);
XREG(OUT4CS, 0x7FCC);
XREG(OUT4BC, 0x7FCD);
XREG(SUDPTRH, 0x7FD4);
XREG(SUDPTRL, 0x7FD5);
XREG(USBCS, 0x7FD6);
XREG(TOGCTL, 0x7FD7);
XREG(USBPAIR, 0x7FDD);
XREG(IN07VAL, 0x7FDE);
XREG(OUT07VAL, 0x7FDF);
/* SRAM data comes back on the 8051 external data bus (the cart's D0-D7 = A16-A23 lines). */
XREG(EXTBUS, 0xFFFF);

/* ---- cart bus control byte (OUTC) --------------------------------------------------------
 * bit0 /WR, bit1 /RD, bit2 /CS (ROM), bit3 /CS2 (SRAM), bit4 bus buffer direction (1 = to the
 * cart), bit5 strobe that latches OUTA as A16-A23 (or as SRAM data). Bits 6-7 are left exactly
 * as the original firmware sets them.
 */
#define C_IDLE        0x9F  /* everything released, buffer towards the cart */
#define C_LATCH_HI    0xBF  /* strobe OUTA into the A16-A23 latch */
#define C_CS          0x9B  /* /CS low: AD0-15 latched as the address */
#define C_CS_WR       0x9A  /* /CS + /WR low: write cycle */
#define C_CS_RD_IN    0x89  /* /CS + /RD low, buffer towards the 8051: read cycle */
#define C_CS_IN       0x8B  /* /CS low, /RD high, buffer towards the 8051 */
#define C_IDLE_IN     0x8F  /* released, buffer towards the 8051 */
#define C_CS2         0x97  /* SRAM /CS2 low */
#define C_CS2_WR      0x96  /* SRAM /CS2 + /WR low */
#define C_CS2_RDBUS   0xB7  /* SRAM /CS2 low, latch off the bus */
#define C_CS2_RD      0xB5  /* SRAM /CS2 + /RD low: data on the 8051 data bus */
#define C_NO_SESSION  0x5F  /* what the original's idle loop drives outside a session */
#define C_SESSION_END 0x6F
#define C_BOOT        0xAF
#define C_SUSPEND     0xEF

#define IRQ_SUDAV 0x01
#define IRQ_SUSP  0x08
#define IRQ_URES  0x10
#define EP2_BIT   0x04
#define EP4_BIT   0x10

/* Timer 0 overflows every 32.8 ms at 24 MHz (65.5 ms at 12 MHz): the clock for deadlines. */
#define TICKS_PROGRAM   61      /* ~2 s for one write buffer (normally well under 1 ms) */
#define TICKS_ERASE     458     /* ~15 s per 128 KiB block (normally ~0.6 s) */

/* ---- state ------------------------------------------------------------------------------ */
static uint16_t ticks;
static uint8_t mode;            /* last command byte; for 0x02 the program sub-mode */
static uint8_t addr_hi;         /* halfword address bits 16-23 (A16-A23 latch) */
static uint8_t addr_mid;        /* halfword address bits 8-15 */
static uint8_t addr_lo;         /* halfword address bits 0-7 */
static uint8_t sram_hi, sram_lo;
static uint16_t sessions;       /* 0x05 / 0x06 reference count */
static __bit rd_relatch;        /* a read crossed a 128 KiB boundary: send the address again */
static uint8_t fill_off;        /* write position in IN2BUF for rom_fill_n */
static uint16_t stream_left;    /* packets still to send for 0x31 / 0x33 */
static uint8_t stream_kind;     /* 0x31 ROM or 0x33 SRAM */
static __bit prog_pending;      /* a write buffer was started and may still be programming */
static uint8_t prog_hi, prog_mid, prog_lo;
static uint16_t prog_since;
static uint8_t flash_timeouts;
static __bit erase_active;
static __bit erase_busy;        /* the current block's erase was started */
static uint8_t erase_block, erase_left, erase_done, erase_status, erase_failed;
static uint16_t erase_since;
static uint8_t configuration, alt_setting;
static __bit remote_wakeup;

/* ---- descriptors (absolute addresses: in program RAM, even, below 0x1B40) --------------- */
__code __at(0x1A00) const uint8_t dscr_device[18] = {
    18, 0x01, 0x00, 0x01,         /* USB 1.0 */
    0x00, 0x00, 0x00, 64,         /* class in interface, EP0 64 bytes */
    0x48, 0x05, 0x05, 0x10,       /* VID 0x0548, PID 0x1005: same as the original firmware */
    FW_MINOR, FW_MAJOR,           /* bcdDevice = firmware version (the original reports 0.01) */
    1, 2, 0, 1,                   /* manufacturer, product, no serial, 1 configuration */
};

#define CFG_LEN (9 + 9 + 10 * 7)
__code __at(0x1A20) const uint8_t dscr_config[CFG_LEN] = {
    9, 0x02, CFG_LEN, 0, 1, 1, 0, 0x80, 100,      /* 1 interface, bus powered, 200 mA */
    9, 0x04, 0, 0, 10, 0xFF, 0, 0, 0,             /* interface 0, 10 endpoints, vendor class */
    7, 0x05, 0x02, 0x02, 64, 0, 0,                /* EP2 OUT bulk: data to the cart */
    7, 0x05, 0x03, 0x02, 64, 0, 0,
    7, 0x05, 0x04, 0x02, 64, 0, 0,                /* EP4 OUT bulk: commands */
    7, 0x05, 0x05, 0x02, 64, 0, 0,
    7, 0x05, 0x06, 0x02, 64, 0, 0,
    7, 0x05, 0x82, 0x02, 64, 0, 0,                /* EP2 IN bulk: data from the cart */
    7, 0x05, 0x83, 0x02, 64, 0, 0,
    7, 0x05, 0x84, 0x02, 64, 0, 0,                /* EP4 IN bulk: short replies */
    7, 0x05, 0x85, 0x02, 64, 0, 0,
    7, 0x05, 0x86, 0x02, 64, 0, 0,
};

__code __at(0x1A80) const uint8_t dscr_lang[4] = {4, 0x03, 0x09, 0x04};
__code __at(0x1A84) const uint8_t dscr_manufacturer[32] = {
    32, 0x03, 'e', 0, 'z', 0, 'f', 0, 'l', 0, 'a', 0, 's', 0, 'h', 0, '2', 0, '-', 0, 'w', 0, 'r', 0,
    'i', 0, 't', 0, 'e', 0, 'r', 0,
};
__code __at(0x1AA4) const uint8_t dscr_product[48] = {
    48, 0x03, 'E', 0, 'Z', 0, '-', 0, 'W', 0, 'r', 0, 'i', 0, 't', 0, 'e', 0, 'r', 0, ' ', 0, 'o', 0,
    'p', 0, 'e', 0, 'n', 0, ' ', 0, 'f', 0, 'i', 0, 'r', 0, 'm', 0, 'w', 0, 'a', 0, 'r', 0, 'e', 0,
};

/* ---- small helpers ---------------------------------------------------------------------- */
static void tick(void)
{
    if (TF0) {
        TF0 = 0;
        ticks++;
    }
}

static void delay_1ms(void) __naked
{
    /* about 1 ms at 24 MHz (3-cycle DJNZ, 4 clocks per cycle); longer at 12 MHz, which is fine.
     * The asm helpers only touch A, B, DPTR and DPS: SDCC assumes they keep R0-R7. */
    __asm
        mov a, #8
    00001$:
        mov b, #250
    00002$:
        djnz b, 00002$
        djnz acc, 00001$
        ret
    __endasm;
}

static void delay_ms(uint16_t ms)
{
    while (ms--)
        delay_1ms();
}

static void bus_out(void)
{
    OEA = 0xFF;
    OEB = 0xFF;
}

static void bus_in(void)
{
    OEA = 0;
    OEB = 0;
}

static void latch_hi(uint8_t a)
{
    OUTA = a;
    OUTC = C_LATCH_HI;
    OUTC = C_IDLE;
}

/* Address phase: A16-A23 into the latch, AD0-15 on the bus, /CS low. */
static void address(uint8_t hi, uint8_t mid, uint8_t lo)
{
    latch_hi(hi);
    OUTA = lo;
    OUTB = mid;
    OUTC = C_CS;
}

/* Two write cycles with one address phase: the cart counts up on /WR, so this reaches the
 * latched address and the next one (both flash chips). */
static void write_twice(uint8_t lo)
{
    OUTA = lo;
    OUTB = 0;
    OUTC = C_CS_WR;
    OUTC = C_CS;
    OUTC = C_CS_WR;
    OUTC = C_IDLE;
}

/* One bus write cycle (what command 0x19 does). */
static void write16(uint8_t hi, uint8_t mid, uint8_t lo, uint8_t dlo, uint8_t dhi)
{
    bus_out();
    address(hi, mid, lo);
    OUTA = dlo;
    OUTB = dhi;
    OUTC = C_CS_WR;
    OUTC = C_CS;
    OUTC = C_IDLE;
}

/* Command 0x34: bits out and in on D0 with /CS low the whole time, as a GBA DMA to the EEPROM does
 * (the EEPROM forgets a half-sent request when /CS goes high). */
static void eeprom_xfer(void)
{
    uint8_t nout = OUT4BUF[4], nin = OUT4BUF[5], i, v;
    for (i = 0; i < 64; i++)
        IN4BUF[i] = 0;
    bus_out();
    address(OUT4BUF[3], OUT4BUF[2], OUT4BUF[1]);
    OUTB = 0;
    for (i = 0; i < nout; i++) {               /* up to 255 bits: 32 bytes from OUT4BUF[6] */
        v = OUT4BUF[6 + (i >> 3)] << (i & 7);
        OUTA = v & 0x80 ? 1 : 0;
        OUTC = C_CS_WR;
        OUTC = C_CS;
    }
    bus_in();
    OUTC = C_CS_IN;
    for (i = 0; i < nin; i++) {                /* up to 255 bits: 32 bytes from IN4BUF[3] */
        OUTC = C_CS_RD_IN;
        v = PINSA;
        OUTC = C_CS_IN;
        if (v & 1)
            IN4BUF[3 + (i >> 3)] |= 0x80 >> (i & 7);
    }
    OUTC = C_IDLE_IN;
    IN4BUF[0] = 'E';
    IN4BUF[1] = 'E';
    IN4BUF[2] = nin;
    IN4BC = 64;
}

/* ---- /CS2 bus (SRAM / FLASH save chips) ---------------------------------------------------- */

static uint8_t flash_fail;      /* bytes that did not program since the last 0x35 command */

static void cs2_write(uint8_t lo, uint8_t hi, uint8_t v)
{
    OEA = 0xFF;
    OEB = 0xFF;
    OUTC = C_IDLE;
    latch_hi(v);                    /* the byte goes into the latch that drives D0-D7 */
    OUTA = lo;
    OUTB = hi;
    OUTC = C_CS2;
    OUTC = C_CS2_WR;
    OUTC = C_CS2;
    OUTC = C_IDLE;
}

static uint8_t cs2_read(uint8_t lo, uint8_t hi)
{
    uint8_t v;
    OEA = 0xFF;
    OEB = 0xFF;
    OUTA = lo;
    OUTB = hi;
    OUTC = C_CS2_RDBUS;
    OUTC = C_CS2_RD;
    v = EXTBUS;
    OUTC = C_LATCH_HI;
    OUTC = C_IDLE;
    return v;
}

/* Program n bytes of OUT2BUF at sram_hi:sram_lo (command 0x35). Each byte: the AMD-style program
 * command, then read it back until it matches (a few tens of microseconds; ~4 ms at most). */
static void flash_program_bytes(uint8_t n)
{
    uint8_t i, v;
    uint16_t tries;
    for (i = 0; i < n; i++) {
        v = OUT2BUF[i];
        if (v != 0xFF && flash_fail != 0xFF) {
            cs2_write(0x55, 0x55, 0xAA);
            cs2_write(0xAA, 0x2A, 0x55);
            cs2_write(0x55, 0x55, 0xA0);
            cs2_write(sram_lo, sram_hi, v);
            for (tries = 2000; tries; tries--)
                if (cs2_read(sram_lo, sram_hi) == v)
                    break;
            if (!tries)
                flash_fail++;
        }
        if (++sram_lo == 0)
            sram_hi++;
    }
}

/* Unarm both buffers of the paired EP2 IN before a new stream (as the original does). */
static void flush_in2(void)
{
    IN2BC = 0;
    IN2BC = 0;
    IN2CS |= 0x02;
    IN3CS |= 0x02;
    IN07IRQ = EP2_BIT;
}

/* ---- hot loops ------------------------------------------------------------------------------
 * Two versions of each. The "slow" ones use the dual data pointer with the same cycle pattern as
 * the original firmware (~50 cycles per halfword). The fast ones reach the port registers with
 * MOVX @R0/@R1, whose high address byte comes from MPAGE (SFR 0x92) = 0x7F, and keep DPTR on the
 * endpoint buffer (~25 cycles). mpage_works() checks at start-up that MOVX @Ri really reaches the
 * registers before the fast loops are used. R0/R1 are saved: SDCC assumes asm helpers keep them.
 */
static __bit fast_loops;

static uint8_t mpage_read(uint8_t lo) __naked
{
    lo;
    __asm
        push 0x00
        mov 0x92, #0x7F         ; MPAGE
        mov r0, dpl
        movx a, @r0
        mov dpl, a
        pop 0x00
        ret
    __endasm;
}

/* n sequential halfword reads into IN2BUF + fill_off (fast version). */
static void rom_fill_n_fast(uint8_t n) __naked
{
    n;
    __asm
        push 0x00
        push 0x01
        mov b, dpl              ; count
        mov dpl, _fill_off      ; DPTR = IN2BUF + fill_off
        mov dph, #0x7E
        mov 0x92, #0x7F         ; MPAGE: @R0/@R1 reach 0x7Fxx
        mov r1, #0x98           ; OUTC
        mov r0, #0x99           ; PINSA (PINSB = next)
    00001$:
        mov a, #0x89            ; /CS + /RD low, buffer towards the 8051
        movx @r1, a
        nop                     ; give the cart time to drive the bus
        nop
        movx a, @r0             ; AD0-7
        movx @dptr, a
        inc dptr
        inc r0
        movx a, @r0             ; AD8-15
        dec r0
        movx @dptr, a
        inc dptr
        mov a, #0x8B            ; /RD high: the cart moves to the next halfword
        movx @r1, a
        djnz b, 00001$
        mov _fill_off, dpl
        pop 0x01
        pop 0x00
        ret
    __endasm;
}

/* 32 halfword write cycles from OUT2BUF at the latched address (fast version). */
static void rom_write32_fast(void) __naked
{
    __asm
        push 0x00
        mov 0x92, #0x7F         ; MPAGE
        mov dptr, #0x7DC0       ; OUT2BUF
        mov b, #32
    00001$:
        mov r0, #0x96           ; OUTA
        movx a, @dptr
        movx @r0, a
        inc dptr
        inc r0                  ; OUTB
        movx a, @dptr
        movx @r0, a
        inc dptr
        inc r0                  ; OUTC
        mov a, #0x9A            ; /WR low
        movx @r0, a
        inc a                   ; 0x9B: /WR high
        movx @r0, a
        djnz b, 00001$
        pop 0x00
        ret
    __endasm;
}

/* n sequential halfword reads into IN2BUF + fill_off. /CS stays low; each /RD advances the cart. */
static void rom_fill_n_slow(uint8_t n) __naked
{
    n;
    __asm
        mov b, dpl              ; count
        mov dpl, _fill_off      ; DPTR0 = IN2BUF + fill_off
        mov dph, #0x7E
    00001$:
        mov 0x86, #1            ; DPS = DPTR1
        mov dptr, #0x7F98       ; OUTC
        mov a, #0x89            ; /CS + /RD low, buffer towards the 8051
        movx @dptr, a
        mov dptr, #0x7F99       ; PINSA
        movx a, @dptr
        mov 0x86, #0
        movx @dptr, a
        inc dptr
        mov 0x86, #1
        mov dptr, #0x7F9A       ; PINSB
        movx a, @dptr
        mov 0x86, #0
        movx @dptr, a
        inc dptr
        mov 0x86, #1
        mov dptr, #0x7F98       ; OUTC
        mov a, #0x8B            ; /RD high: the cart moves to the next halfword
        movx @dptr, a
        djnz b, 00001$
        mov 0x86, #0
        mov _fill_off, dpl
        ret
    __endasm;
}

/* 32 halfword write cycles from OUT2BUF at the latched address (the cart counts up on /WR). */
static void rom_write32_slow(void) __naked
{
    __asm
        mov dptr, #0x7DC0       ; OUT2BUF (DPTR0)
        mov b, #32
    00001$:
        movx a, @dptr
        mov 0x86, #1
        mov dptr, #0x7F96       ; OUTA
        movx @dptr, a
        mov 0x86, #0
        inc dptr
        movx a, @dptr
        mov 0x86, #1
        mov dptr, #0x7F97       ; OUTB
        movx @dptr, a
        mov dptr, #0x7F98       ; OUTC
        mov a, #0x9A            ; /WR low
        movx @dptr, a
        inc a                   ; 0x9B: /WR high
        movx @dptr, a
        mov 0x86, #0
        inc dptr
        djnz b, 00001$
        ret
    __endasm;
}

static void rom_fill_n(uint8_t n)
{
    if (fast_loops)
        rom_fill_n_fast(n);
    else
        rom_fill_n_slow(n);
}

static void rom_write32(void)
{
    if (fast_loops)
        rom_write32_fast();
    else
        rom_write32_slow();
}

/* MOVX @Ri must read the same as MOVX @DPTR for two registers, and the RAM bytes that a missing
 * MPAGE would read instead (0x00DD/0x00DE) must not give the same answer by chance. */
static uint8_t mpage_works(void)
{
    uint8_t pair = USBPAIR, val = IN07VAL;
    uint8_t ram_pair = *(volatile __xdata uint8_t *)0x00DD;
    uint8_t ram_val = *(volatile __xdata uint8_t *)0x00DE;
    if (ram_pair == pair && ram_val == val)
        return 0;                   /* cannot tell: stay on the slow loops */
    return mpage_read(0xDD) == pair && mpage_read(0xDE) == val;
}

/* ---- reads -------------------------------------------------------------------------------- */

static void rom_start(void)
{
    rd_relatch = 0;
    bus_out();
    address(addr_hi, addr_mid, addr_lo);
    bus_in();
}

/* One packet (32 halfwords) of a ROM read, re-sending the address at 128 KiB boundaries. */
static void rom_packet(void)
{
    uint8_t left = 32, n, old;
    fill_off = 0;
    while (left) {
        if (rd_relatch) {
            rd_relatch = 0;
            OUTC = C_IDLE;
            bus_out();
            address(addr_hi, addr_mid, addr_lo);
            bus_in();
        }
        n = left;
        if (addr_mid == 0xFF && addr_lo != 0 && (uint8_t)(0 - addr_lo) < n)
            n = 0 - addr_lo;    /* halfwords left before the boundary */
        rom_fill_n(n);
        left -= n;
        old = addr_lo;
        addr_lo += n;
        if (addr_lo < old && ++addr_mid == 0) {
            addr_hi++;
            rd_relatch = 1;
        }
    }
}

static void sram_packet(void)
{
    uint8_t i;
    for (i = 0; i < 64; i++) {
        OUTA = sram_lo;
        OUTB = sram_hi;
        OUTC = C_CS2_RDBUS;
        OUTC = C_CS2_RD;
        IN2BUF[i] = EXTBUS;
        OUTC = C_LATCH_HI;
        if (++sram_lo == 0)
            sram_hi++;
    }
}

static void stream_step(void)       /* counted reads: keep both EP2 IN buffers full */
{
    if (IN2CS & 0x02)
        return;                     /* no free buffer */
    if (stream_kind == 0x31)
        rom_packet();
    else
        sram_packet();
    IN2BC = 64;
    if (--stream_left == 0)
        OUTC = C_IDLE;              /* done: release the cart */
}

/* ---- writes ------------------------------------------------------------------------------- */

static void sram_write(uint8_t n)
{
    uint8_t i;
    for (i = 0; i < n; i++) {
        OUTA = OUT2BUF[i];
        OUTC = C_LATCH_HI;          /* the byte goes into the latch that drives D0-D7 */
        OUTC = C_IDLE;
        OUTA = sram_lo;
        OUTB = sram_hi;
        OUTC = C_CS2;
        OUTC = C_CS2_WR;
        OUTC = C_IDLE;
        if (++sram_lo == 0)
            sram_hi++;
    }
}

/* Toggle check on both chips (low bytes of two consecutive halfwords, read twice).
 * Returns 1 while either chip is still busy. */
static uint8_t flash_busy(uint8_t hi, uint8_t mid, uint8_t lo)
{
    uint8_t a, b, c, d;
    bus_out();
    address(hi, mid, lo);
    OEA = 0;
    OUTC = C_CS_RD_IN;
    a = PINSA;
    OUTC = C_CS_IN;
    OUTC = C_CS_RD_IN;
    b = PINSA;
    OUTC = C_IDLE;
    OEA = 0xFF;
    OUTA = lo;
    OUTB = mid;
    OUTC = C_CS;
    OEA = 0;
    OUTC = C_CS_RD_IN;
    c = PINSA;
    OUTC = C_CS_IN;
    OUTC = C_CS_RD_IN;
    d = PINSA;
    OUTC = C_IDLE;
    OEA = 0xFF;
    return a != c || b != d;
}

/* Blocking wait used only by command 0x02 (as the original), with a deadline. */
static void flash_wait_ready(uint8_t hi, uint8_t mid, uint8_t lo)
{
    uint16_t since = ticks;
    while (flash_busy(hi, mid, lo)) {
        tick();
        if ((uint16_t)(ticks - since) > TICKS_PROGRAM) {
            flash_timeouts++;
            break;
        }
    }
}

/* Has the last write buffer finished? Never waits. */
static uint8_t program_ready(void)
{
    if (!prog_pending)
        return 1;
    if (!flash_busy(prog_hi, prog_mid, prog_lo)) {
        prog_pending = 0;
        return 1;
    }
    if ((uint16_t)(ticks - prog_since) > TICKS_PROGRAM) {
        flash_timeouts++;
        prog_pending = 0;
        return 1;
    }
    return 0;
}

/* AMD unlock (AA to 0xAAA/0xAAB, 55 to 0x554/0x555) on both chips. */
static void flash_unlock(void)
{
    bus_out();
    latch_hi(0);
    OUTA = 0xAA;
    OUTB = 0x0A;
    OUTC = C_CS;
    write_twice(0xAA);
    OUTA = 0x54;
    OUTB = 0x05;
    OUTC = C_CS;
    write_twice(0x55);
}

/* Program mode 0x66, one 64-byte packet: AMD "write to buffer", 16 halfwords per chip. */
static void flash_program_packet(void)
{
    flash_unlock();
    address(addr_hi, 0, 0);         /* sector address */
    write_twice(0x25);              /* write to buffer */
    OUTC = C_CS;                    /* new address phase: only the sector bits matter */
    OUTA = 0x0F;                    /* word count - 1 */
    OUTB = 0;
    OUTC = C_CS_WR;
    OUTC = C_CS;
    OUTC = C_CS_WR;
    OUTC = C_IDLE;
    OUTC = C_IDLE;
    OUTA = addr_lo;
    OUTB = addr_mid;
    OUTC = C_CS;
    rom_write32();
    address(addr_hi, 0, 0);
    write_twice(0x29);              /* program buffer to flash */
    OUTC = C_IDLE;
    prog_hi = addr_hi;              /* poll here next time, while it programs */
    prog_mid = addr_mid;
    prog_lo = addr_lo;
    prog_since = ticks;
    prog_pending = 1;
    if (addr_lo >= 0xE0)            /* no carry into A16-A23, as in the original */
        addr_mid++;
    addr_lo += 0x20;
}

/* ---- program modes of the other flash families (0x65, 0x67, 0x68, 0x69) ---------------------
 * Ports of the original firmware's routines, port write by port write, so the cart sees the same
 * bus writes (tests/golden, tools/ezsim/fwcompare.py). Where the original reused whatever address
 * was left on the bus (the setup writes of 0x65 and 0x69), so do these. Status waits read back
 * as the original does but have a deadline. */

static uint8_t prog_flag;           /* OUT4BUF[5] of the 0x02 command (0x5A: 0x69 page step) */
static uint16_t page_cnt;           /* 0x69: halfwords written into the current page */

static void cyc(uint8_t n)          /* n write cycles of OUTB:OUTA at the counting address */
{
    while (n--) {
        OUTC = C_CS_WR;
        OUTC = C_CS;
    }
}

static void put(uint8_t lo, uint8_t mid)    /* address phase with the latch as it is */
{
    OUTA = lo;
    OUTB = mid;
    OUTC = C_CS;
}

static void cmd_n(uint8_t v, uint8_t n)
{
    OUTA = v;
    OUTB = 0;
    cyc(n);
}

/* Read n status bytes (low byte, consecutive halfwords) at hi:mid:lo until all are 0x80. */
static void wait_status(uint8_t hi, uint8_t mid, uint8_t lo, uint8_t n)
{
    uint16_t since = ticks;
    uint8_t i, ok;
    for (;;) {
        bus_out();
        latch_hi(hi);
        put(lo, mid);
        OEA = 0;
        ok = 1;
        for (i = 0; i < n; i++) {
            OUTC = C_CS_RD_IN;
            if (PINSA != 0x80)
                ok = 0;
            OUTC = C_CS_IN;
        }
        OEA = 0xFF;
        OUTC = C_IDLE;
        if (ok)
            return;
        tick();
        if ((uint16_t)(ticks - since) > TICKS_PROGRAM) {
            flash_timeouts++;
            return;
        }
    }
}

/* AMD toggle wait (0x68): two reads in a row that agree. */
static void wait_toggle(uint8_t hi, uint8_t mid, uint8_t lo)
{
    uint16_t since = ticks;
    uint8_t a, b;
    do {
        bus_out();
        latch_hi(hi);
        put(lo, mid);
        OEA = 0;
        OUTC = C_CS_RD_IN;
        a = PINSA;
        OUTC = C_CS_IN;
        OEA = 0xFF;
        OUTC = C_IDLE;
        put(lo, mid);
        OEA = 0;
        OUTC = C_CS_RD_IN;
        b = PINSA;
        OEA = 0xFF;
        OUTC = C_IDLE;
        tick();
        if ((uint16_t)(ticks - since) > TICKS_PROGRAM) {
            flash_timeouts++;
            return;
        }
    } while (a != b);
}

static void step_lo(uint8_t n)      /* addr_lo += n, carry into addr_mid (never into addr_hi) */
{
    if ((uint8_t)(addr_lo + n) < addr_lo)
        addr_mid++;
    addr_lo += n;
}

static void setup_other(void)       /* the 0x02 command for modes 0x65, 0x67, 0x68, 0x69 */
{
    bus_out();
    if (mode == 0x65) {             /* Intel J3: read status at the address left on the bus */
        OUTC = C_IDLE;
        OUTC = C_CS;
        cmd_n(0x70, 2);
        wait_status(addr_hi, 0, 0, 2);
        latch_hi(addr_hi);
    } else if (mode == 0x67) {
        latch_hi(addr_hi);
        put(addr_lo, addr_mid);
        cmd_n(0x70, 4);
        wait_status(addr_hi, addr_mid, addr_lo, 4);
        latch_hi(addr_hi);
    } else if (mode == 0x68) {
        wait_toggle(addr_hi, addr_mid, addr_lo);
    } else {                        /* 0x69 */
        latch_hi(addr_hi);
        OUTC = C_CS;                /* as the original: OUTA still holds addr_hi */
        OUTA = addr_lo;
        OUTB = addr_mid;
        cmd_n(0x70, 4);
        wait_status(addr_hi, addr_mid, addr_lo, 4);
        page_cnt = 0;
    }
}

static void unlock_at(uint8_t hi)   /* AA to 0x555, 55 to 0x2AA (one x16 chip) */
{
    latch_hi(hi);
    put(0x55, 0x05);
    cmd_n(0xAA, 1);
    OUTC = C_IDLE;
    put(0xAA, 0x02);
    cmd_n(0x55, 1);
}

static void program_other(void)     /* one 64-byte packet from OUT2BUF */
{
    uint8_t i, j, k, lo;
    bus_out();
    if (mode == 0x65) {             /* Intel write to buffer: E8, count, 16 words per chip, D0 */
        wait_status(addr_hi, 0, 0, 2);
        bus_out();
        latch_hi(addr_hi);
        put(0, 0);
        cmd_n(0xE8, 2);
        cmd_n(0x0F, 2);
        OUTC = C_IDLE;
        put(addr_lo, addr_mid);
        rom_write32();
        cmd_n(0xD0, 2);
        step_lo(0x20);
        OUTC = C_IDLE;
    } else if (mode == 0x67) {      /* word program on 4 chips, 4 halfwords at a time */
        latch_hi(addr_hi);
        put(addr_lo, addr_mid);
        lo = addr_lo;
        k = 0;
        for (i = 0; i < 8; i++) {
            cmd_n(0x40, 4);
            OUTC = C_IDLE;
            put(lo, addr_mid);
            for (j = 0; j < 4; j++) {
                OUTB = OUT2BUF[k + 1];
                OUTA = OUT2BUF[k];
                OUTC = C_CS_WR;
                OUTC = C_CS;
                k += 2;
            }
            OUTC = C_IDLE;
            wait_status(addr_hi, addr_mid, lo + 3, 1);
            latch_hi(addr_hi);
            put(lo + 4, addr_mid);  /* the original's counter stood here after the status read */
            lo += 4;
        }
        step_lo(0x20);
        OUTC = C_IDLE;
    } else if (mode == 0x68 && addr_hi < 0x80) {    /* one AMD chip, write buffer of 16 words */
        k = 0;
        for (i = 0; i < 2; i++) {
            wait_toggle(addr_hi, addr_mid, addr_lo);
            bus_out();
            unlock_at(0);
            latch_hi(addr_hi);
            put(0, addr_mid);
            cmd_n(0x25, 1);
            OUTC = C_IDLE;
            put(0, addr_mid);
            cmd_n(0x0F, 1);
            latch_hi(addr_hi);
            put(addr_lo, addr_mid);
            for (j = 0; j < 16; j++) {
                OUTA = OUT2BUF[k];
                OUTB = OUT2BUF[k + 1];
                OUTC = C_CS_WR;
                OUTC = C_CS;
                k += 2;
            }
            latch_hi(addr_hi);
            put(0, addr_mid);
            cmd_n(0x29, 1);
            step_lo(0x10);
            OUTC = C_IDLE;
        }
    } else if (mode == 0x68) {      /* upper bank: single-word program, 32 words */
        k = 0;
        for (i = 0; i < 32; i++) {
            bus_out();
            unlock_at(addr_hi);
            OUTC = C_IDLE;
            put(0x55, 0x05);
            cmd_n(0xA0, 1);
            OUTC = C_IDLE;
            put(addr_lo, addr_mid);
            OUTA = OUT2BUF[k];
            OUTB = OUT2BUF[k + 1];
            OUTC = C_CS_WR;
            OUTC = C_CS;
            k += 2;
            wait_toggle(addr_hi, addr_mid, addr_lo);
            step_lo(1);
        }
    } else {                        /* 0x69: 1 KiB pages over 4 chips: 41, 512 halfwords, 0E, D0 */
        latch_hi(addr_hi);
        if (page_cnt == 0) {
            put(addr_lo, addr_mid);
            cmd_n(0x41, 4);
            OUTC = C_IDLE;
            put(addr_lo, addr_mid);
            rom_write32();
            page_cnt = 0x20;
            return;
        }
        {
            uint16_t a = ((uint16_t)addr_mid << 8 | addr_lo) + page_cnt;    /* where the counter stood */
            put((uint8_t)a, (uint8_t)(a >> 8));
        }
        rom_write32();
        if (page_cnt < 0x1C1) {
            page_cnt += 0x20;
            return;
        }
        page_cnt = 0;
        OUTC = C_IDLE;
        latch_hi(addr_hi);
        put(addr_lo, addr_mid);
        cmd_n(0x0E, 4);
        OUTC = C_IDLE;
        put(addr_lo, addr_mid);
        cmd_n(0xD0, 4);
        OUTC = C_IDLE;
        wait_status(addr_hi, addr_mid, addr_lo, 4);
        if (prog_flag == 0x5A) {
            if (addr_mid >= 0xFE)
                addr_hi++;
            addr_mid += 2;
        } else {
            step_lo(0x80);
        }
    }
}

/* ---- erase (command 0x32), one step per main-loop pass ------------------------------------ */

static void erase_sequence(uint8_t chip)    /* chip 0: 0xAAA/0x554, chip 1: 0xAAB/0x555 */
{
    write16(0, 0x0A, 0xAA + chip, 0xAA, 0);
    write16(0, 0x05, 0x54 + chip, 0x55, 0);
    write16(0, 0x0A, 0xAA + chip, 0x80, 0);
    write16(0, 0x0A, 0xAA + chip, 0xAA, 0);
    write16(0, 0x05, 0x54 + chip, 0x55, 0);
    write16(erase_block, 0, chip, 0x30, 0);
}

static uint8_t read_low(uint8_t hi, uint8_t lo, uint8_t *high)
{
    uint8_t v;
    bus_out();
    address(hi, 0, lo);
    bus_in();
    OUTC = C_CS_RD_IN;
    v = PINSA;
    *high = PINSB;
    OUTC = C_CS_IN;
    OUTC = C_IDLE_IN;
    return v;
}

static void erase_reply(void)
{
    uint8_t i;
    for (i = 0; i < 64; i++)
        IN4BUF[i] = 0;
    IN4BUF[0] = 'E';
    IN4BUF[1] = 'R';
    IN4BUF[2] = erase_status;
    IN4BUF[3] = erase_done;
    IN4BUF[4] = erase_failed;
    IN4BC = 64;
}

static void erase_step(void)
{
    uint8_t a, b, c, d;
    if (!erase_busy) {
        erase_sequence(0);
        erase_sequence(1);
        erase_since = ticks;
        erase_busy = 1;
        return;
    }
    a = read_low(erase_block, 0, &b);
    c = read_low(erase_block, 1, &d);
    if ((a & b & c & d) == 0xFF) {  /* both chips read FFFF: block erased */
        erase_busy = 0;
        erase_done++;
        erase_block++;
        if (--erase_left == 0) {
            erase_active = 0;
            erase_reply();
        }
    } else if ((uint16_t)(ticks - erase_since) > TICKS_ERASE) {
        erase_busy = 0;
        erase_active = 0;
        erase_status = 1;
        erase_failed = erase_block;
        erase_reply();
    }
}

/* ---- endpoint handlers ------------------------------------------------------------------ */

static void ep2_in_done(void)       /* the host took a packet from EP 0x82 (original streams) */
{
    IN07IRQ = EP2_BIT;
    if (mode == 0x01) {
        rom_packet();
        IN2BC = 64;
    } else if (mode == 0x03) {
        sram_packet();
        IN2BC = 64;
    }
}

/* A data packet arrived on EP 0x02. Returns 0 if it has to wait (flash still busy). */
static uint8_t ep2_out_data(void)
{
    if (mode == 0x04) {
        sram_write(OUT2BC);
    } else if (mode == 0x35) {
        flash_program_bytes(OUT2BC);
    } else if (mode == 0x66) {
        if (!program_ready())
            return 0;
        flash_program_packet();
    } else if (mode >= 0x65 && mode <= 0x69) {
        program_other();
    }
    OUT07IRQ = EP2_BIT;
    OUT2BC = 0;                     /* give the buffer back to USB */
    return 1;
}

static void status_reply(void)
{
    uint8_t i;
    for (i = 0; i < 64; i++)
        IN4BUF[i] = 0;
    IN4BUF[0] = 'E';
    IN4BUF[1] = 'Z';
    IN4BUF[2] = 'O';
    IN4BUF[3] = 'F';
    IN4BUF[4] = FW_MAJOR;
    IN4BUF[5] = FW_MINOR;
    IN4BUF[6] = flash_timeouts;
    IN4BUF[7] = (erase_active ? 1 : 0) | (prog_pending ? 2 : 0) | (stream_left ? 4 : 0) | (fast_loops ? 8 : 0);
    IN4BUF[8] = (uint8_t)sessions;
    IN4BUF[9] = erase_status;
    IN4BUF[12] = flash_fail;
    IN4BUF[10] = erase_done;
    IN4BUF[11] = erase_failed;
    IN4BC = 64;
}

static void command(void)           /* a command packet arrived on EP 0x04 */
{
    mode = OUT4BUF[0];
    if (mode != 0x30) {
        stream_left = 0;            /* any command ends a counted stream */
        prog_pending = 0;           /* and a program run: the host waits after it, as before */
    }
    switch (mode) {
    case 0x01:                      /* ROM read stream (original: refilled as the host reads) */
        addr_lo = OUT4BUF[1];
        addr_mid = OUT4BUF[2];
        addr_hi = OUT4BUF[3];
        rom_start();
        flush_in2();
        rom_packet();
        IN2BC = 64;
        break;
    case 0x02:                      /* program mode; data follows on EP 0x02 */
        mode = OUT4BUF[4];
        addr_lo = OUT4BUF[1];
        addr_mid = OUT4BUF[2];
        addr_hi = OUT4BUF[3];
        prog_flag = OUT4BUF[5];
        if (mode == 0x66) {
            bus_out();
            flash_wait_ready(addr_hi, addr_mid, addr_lo);
            prog_pending = 0;
        } else if (mode >= 0x65 && mode <= 0x69) {
            setup_other();
        }
        break;
    case 0x03:                      /* SRAM read stream */
        bus_out();
        sram_lo = OUT4BUF[1];
        sram_hi = OUT4BUF[2];
        flush_in2();
        OUTC = C_IDLE;
        sram_packet();
        IN2BC = 64;
        break;
    case 0x35:                      /* FLASH save program; data follows on EP 0x02 */
        sram_lo = OUT4BUF[1];
        sram_hi = OUT4BUF[2];
        flash_fail = 0;
        OUTC = C_IDLE;
        break;
    case 0x04:                      /* SRAM write; data follows on EP 0x02 */
        bus_out();
        sram_lo = OUT4BUF[1];
        sram_hi = OUT4BUF[2];
        OUTC = C_IDLE;
        break;
    case 0x05:                      /* open session */
        if (sessions == 0)
            OUTC = C_IDLE;
        sessions++;
        break;
    case 0x06:                      /* close session */
        if (sessions == 1)
            OUTC = C_SESSION_END;
        if (sessions)
            sessions--;
        break;
    case 0x14:
        IN6BC = 64;
        break;
    case 0x19:                      /* single halfword write */
        write16(OUT4BUF[3], OUT4BUF[2], OUT4BUF[1], OUT4BUF[4], OUT4BUF[5]);
        break;
    case 0x1A:                      /* single halfword read, reply on EP 0x84 */
        bus_out();
        address(OUT4BUF[3], OUT4BUF[2], OUT4BUF[1]);
        bus_in();
        OUTC = C_CS_RD_IN;
        IN4BUF[0] = PINSA;
        IN4BUF[1] = PINSB;
        OUTC = C_CS_IN;
        OUTC = C_IDLE_IN;
        IN4BC = 64;
        break;
    case 0x1F:
        IN4BC = 64;
        break;
    case 0x20:                      /* single SRAM byte write */
        OEA = 0xFF;
        OUTC = C_IDLE;
        latch_hi(OUT4BUF[3]);
        OUTA = OUT4BUF[1];
        OUTB = OUT4BUF[2];
        OUTC = C_CS2;
        OUTC = C_CS2_WR;
        OUTC = C_CS2;
        OUTC = C_IDLE;
        break;
    case 0x21:                      /* single SRAM byte read, reply on EP 0x84 */
        OEA = 0xFF;
        OUTA = OUT4BUF[1];
        OUTB = OUT4BUF[2];
        OUTC = C_CS2_RDBUS;
        OUTC = C_CS2_RD;
        IN4BUF[0] = EXTBUS;
        OUTC = C_LATCH_HI;
        IN4BC = 64;
        break;
    case 0x30:                      /* status */
        status_reply();
        break;
    case 0x31:                      /* counted ROM read */
        addr_lo = OUT4BUF[1];
        addr_mid = OUT4BUF[2];
        addr_hi = OUT4BUF[3];
        stream_left = OUT4BUF[4] | (uint16_t)OUT4BUF[5] << 8;
        stream_kind = 0x31;
        flush_in2();
        if (stream_left)
            rom_start();
        break;
    case 0x32:                      /* erase blocks in the background */
        erase_block = OUT4BUF[1];
        erase_left = OUT4BUF[2];
        erase_done = 0;
        erase_status = 0;
        erase_failed = 0;
        erase_busy = 0;
        erase_active = erase_left != 0;
        if (!erase_active)
            erase_reply();
        break;
    case 0x34:                      /* serial EEPROM transfer (original carts) */
        eeprom_xfer();
        break;
    case 0x33:                      /* counted SRAM read */
        bus_out();
        sram_lo = OUT4BUF[1];
        sram_hi = OUT4BUF[2];
        stream_left = OUT4BUF[3] | (uint16_t)OUT4BUF[4] << 8;
        stream_kind = 0x33;
        flush_in2();
        OUTC = C_IDLE;
        break;
    default:
        break;
    }
    OUT07IRQ = EP4_BIT;
    OUT4BC = 0;
}

/* ---- control endpoint (standard requests only) ------------------------------------------ */

static volatile __xdata uint8_t *ep_cs(uint8_t ep)
{
    return (volatile __xdata uint8_t *)((ep & 0x80 ? 0x7FB4 : 0x7FC4) + 2 * (ep & 0x07));
}

static void send_string(const __code uint8_t *s)
{
    uint8_t n = s[0], i;
    if (SETUPDAT[7] == 0 && SETUPDAT[6] < n)
        n = SETUPDAT[6];
    for (i = 0; i < n; i++)
        IN0BUF[i] = s[i];
    IN0BC = n;
}

static void setup(void)
{
    uint8_t ok = 1;
    uint8_t rt = SETUPDAT[0];
    switch (SETUPDAT[1]) {
    case 0x00:                      /* GET_STATUS */
        IN0BUF[1] = 0;
        if (rt == 0x80)
            IN0BUF[0] = remote_wakeup ? 0x02 : 0x00;    /* bus powered */
        else if (rt == 0x81)
            IN0BUF[0] = 0;
        else if (rt == 0x82)
            IN0BUF[0] = *ep_cs(SETUPDAT[4]) & 0x01;
        else
            ok = 0;
        if (ok)
            IN0BC = 2;
        break;
    case 0x01:                      /* CLEAR_FEATURE */
    case 0x03:                      /* SET_FEATURE */
        if (rt == 0x00 && SETUPDAT[2] == 1) {
            remote_wakeup = SETUPDAT[1] == 0x03;
        } else if (rt == 0x02 && SETUPDAT[2] == 0) {
            if (SETUPDAT[1] == 0x03) {
                *ep_cs(SETUPDAT[4]) = 0x01;
            } else {
                *ep_cs(SETUPDAT[4]) = 0x00;
                TOGCTL = ((SETUPDAT[4] & 0x80) >> 3) | (SETUPDAT[4] & 0x07);
                TOGCTL |= 0x20;     /* reset the data toggle */
            }
        } else {
            ok = 0;
        }
        break;
    case 0x06:                      /* GET_DESCRIPTOR */
        switch (SETUPDAT[3]) {
        case 0x01:
            SUDPTRH = (uint16_t)dscr_device >> 8;
            SUDPTRL = (uint16_t)dscr_device & 0xFF;
            break;
        case 0x02:
            if (SETUPDAT[2] == 0) {
                SUDPTRH = (uint16_t)dscr_config >> 8;
                SUDPTRL = (uint16_t)dscr_config & 0xFF;
            } else {
                ok = 0;
            }
            break;
        case 0x03:
            if (SETUPDAT[2] == 0)
                send_string(dscr_lang);
            else if (SETUPDAT[2] == 1)
                send_string(dscr_manufacturer);
            else if (SETUPDAT[2] == 2)
                send_string(dscr_product);
            else
                ok = 0;
            break;
        default:
            ok = 0;
        }
        break;
    case 0x08:                      /* GET_CONFIGURATION */
        IN0BUF[0] = configuration;
        IN0BC = 1;
        break;
    case 0x09:                      /* SET_CONFIGURATION */
        configuration = SETUPDAT[2];
        break;
    case 0x0A:                      /* GET_INTERFACE */
        IN0BUF[0] = alt_setting;
        IN0BC = 1;
        break;
    case 0x0B:                      /* SET_INTERFACE */
        alt_setting = SETUPDAT[2];
        break;
    default:
        ok = 0;
    }
    if (!ok)
        EP0CS |= 0x01;              /* stall */
    EP0CS |= 0x02;                  /* clear HSNAK: finish the status stage */
}

static void usb_reset(void)
{
    stream_left = 0;
    IN2BC = 0;
    IN2BC = 0;
    IN2CS |= 0x02;
    IN3CS |= 0x02;
    IN4BC = 0;
    IN4BC = 0;
    IN4CS |= 0x02;
    IN5CS |= 0x02;
}

/* Woken from idle by USB resume. */
void resume_isr(void) __interrupt(6)
{
    EICON &= ~0x10;
}

static void suspend(void)
{
    OUTC = C_SUSPEND;
    EICON |= 0x20;                  /* resume interrupt */
    EA = 1;
    do {
        USBCS |= 0x80;              /* clear WAKESRC */
        PCON |= 0x01;               /* idle until resume */
        __asm
            nop
            nop
            nop
            nop
            nop
        __endasm;
    } while (!remote_wakeup && (USBCS & 0x80));
    if (USBCS & 0x80) {             /* woken by the WAKEUP pin: signal resume to the host */
        USBCS |= 0x01;
        delay_ms(20);
        USBCS &= ~0x01;
    }
    EA = 0;
    OUTC = C_SESSION_END;
}

/* ---- start-up and main loop --------------------------------------------------------------- */

static void renumerate(void)
{
    USBCS |= 0x08;                  /* DISCON */
    USBCS &= ~0x04;                 /* DISCOE off: release D+ */
    USBCS |= 0x08;
    USBCS |= 0x02;                  /* RENUM: this firmware answers the control requests */
    delay_ms(RENUM_MS);
    USBIRQ = 0xFF;
    IN07IRQ = 0xFF;
    OUT07IRQ = 0xFF;
    EXIF &= ~0x10;
    USBCS &= ~0x08;
    USBCS |= 0x04;                  /* reconnect */
}

static uint8_t bus_in_use(void)
{
    return stream_left || erase_active || prog_pending
        || mode == 0x01 || mode == 0x03 || mode == 0x04 || mode == 0x35 || (mode >= 0x65 && mode <= 0x69);
}

void main(void)
{
    EA = 0;
    USBPAIR = 0x1B;                 /* EP2/3 and EP4/5 paired (double buffered), IN and OUT */
    IN07VAL |= 0x7C;                /* EP2-EP6 valid */
    OUT07VAL |= 0x7C;
    PORTACFG = 0;
    PORTBCFG = 0;
    PORTCCFG = 0;
    OEA = 0;
    OEB = 0;
    OEC = 0xFF;
    OUTC = C_BOOT;
    TMOD = (TMOD & 0xF0) | 0x01;    /* timer 0: 16-bit, free running */
    TR0 = 1;
    fast_loops = mpage_works();
    renumerate();
    CKCON &= 0xF8;                  /* MOVX without stretch cycles */

    for (;;) {
        tick();
        if (USBIRQ & IRQ_SUDAV) {
            EXIF &= ~0x10;
            USBIRQ = IRQ_SUDAV;
            setup();
        } else if (USBIRQ & IRQ_URES) {
            EXIF &= ~0x10;
            USBIRQ = IRQ_URES;
            usb_reset();
        } else if (USBIRQ & IRQ_SUSP) {
            EXIF &= ~0x10;
            USBIRQ = IRQ_SUSP;
            suspend();
        } else if (IN07IRQ & EP2_BIT) {
            ep2_in_done();
        /* OUT endpoints: poll the busy bit (0 = a buffer with data is ours), not the IRQ bit. With
         * paired buffers a second packet can arrive while the first is handled, and its IRQ is then
         * lost; the packet would wait until the next one came (seen on hardware: the last packet of a
         * transfer was left behind). The original firmware never arms them at start-up either: the
         * core leaves OUT endpoints armed after reset. */
        } else if (!(OUT2CS & 0x02)) {
            /* data before the next command: a command must not overtake data still queued */
            ep2_out_data();
        } else if (!(OUT4CS & 0x02)) {
            /* During an erase only the status command runs. Any other command also waits until the
             * last write buffer has been programmed, so the host needs no fixed pause after data. */
            if (OUT4BUF[0] == 0x30 || (!erase_active && program_ready()))
                command();
        }
        if (stream_left)
            stream_step();
        if (erase_active)
            erase_step();
        if (sessions == 0 && !bus_in_use())
            OUTC = C_NO_SESSION;    /* as the original's idle loop */
    }
}
