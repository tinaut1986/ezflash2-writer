@ Save routines for games that save with FLASH or EEPROM, rewritten to use the EZ-Flash II battery SRAM.
@ ezflash2/savepatch.py appends this code after the game's data and points the game's save library at it:
@   FLASH (64 KiB and FLASH1M 128 KiB): the chip table's program / erase chip / erase sector routines,
@     and the FLASH1M bank switch (through a jump at its start);
@   EEPROM: the read and program routines of one 8-byte block (through a jump at their start).
@ Reads of FLASH data need nothing: the library reads 0x0E000000 byte by byte, which is where the SRAM is.
@ All code is Thumb and position independent. Build: python tools/build_save_patch.py
@
@ SRAM layout seen by the game (the loader maps the game's save area at 0x0E000000 before starting it):
@   FLASH 64 KiB: sector n at 0x0E000000 + n * 4 KiB.
@   FLASH1M: bank b (64 KiB) is chosen with the cart's SRAM window register 0x09C00000 (4 KiB units):
@     base + b * 16, where `base` is the game's save offset in SRAM, written into the code below by the app
@     (and moved by the app whenever the save moves; see savepatch.base_sites).
@   EEPROM: block n (8 bytes) at 0x0E000000 + n * 8, bytes in reverse order (the order GBATA-style patches
@     used, so saves made with those patched ROMs keep working).

    .syntax unified
    .thumb
    .section .text
    .global _start
_start:
magic:      .ascii  "EZ2SAVE1"
@ offsets from _start, read by savepatch.py: entry points, then the data the app sets
            .hword  flash_program - _start
            .hword  flash_erase_chip - _start
            .hword  flash_erase_sector - _start
            .hword  flash_bank - _start
            .hword  eeprom_read - _start
            .hword  eeprom_write - _start
            .hword  mode - _start
            .hword  bank_base - _start

@ r0 = sector (0-15, or 0-31 on FLASH1M) -> r0 = its address at 0x0E000000 (switches the bank on FLASH1M).
@ r1-r3 are clobbered (bank switch): callers keep what they need in r4-r6.
    .thumb_func
sector_addr:
    push    {r4, lr}
    lsls    r4, r0, #28
    lsrs    r4, r4, #16             @ (sector & 15) * 4 KiB
    adr     r1, mode
    ldr     r1, [r1]
    cmp     r1, #0
    beq     1f
    lsrs    r0, r0, #4              @ bank
    bl      flash_bank
1:  movs    r0, #0xE0
    lsls    r0, r0, #20             @ 0x0E000000
    adds    r0, r0, r4
    pop     {r4}
    pop     {r1}
    bx      r1

@ u16 ProgramFlashSector(u16 sector, u8 *src): 4 KiB from src. Returns 0 (done).
    .thumb_func
flash_program:
    push    {r4, r5, lr}
    adds    r5, r1, #0
    bl      sector_addr
    movs    r2, #1
    lsls    r2, r2, #12
2:  ldrb    r3, [r5]
    strb    r3, [r0]
    adds    r5, #1
    adds    r0, #1
    subs    r2, #1
    bne     2b
    movs    r0, #0
    pop     {r4, r5}
    pop     {r1}
    bx      r1

@ u16 EraseFlashSector(u16 sector): fills it with 0xFF. Returns 0.
    .thumb_func
flash_erase_sector:
    push    {r4, lr}
    bl      sector_addr
    movs    r2, #1
    lsls    r2, r2, #12
    movs    r3, #0xFF
3:  strb    r3, [r0]
    adds    r0, #1
    subs    r2, #1
    bne     3b
    movs    r0, #0
    pop     {r4}
    pop     {r1}
    bx      r1

@ u16 EraseFlashChip(void): every sector (16, or 32 on FLASH1M). Returns 0.
    .thumb_func
flash_erase_chip:
    push    {r4, r5, lr}
    movs    r5, #16
    adr     r0, mode
    ldr     r0, [r0]
    cmp     r0, #0
    beq     4f
    movs    r5, #32
4:  movs    r4, #0
5:  adds    r0, r4, #0
    bl      flash_erase_sector
    adds    r4, #1
    cmp     r4, r5
    blo     5b
    movs    r0, #0
    pop     {r4, r5}
    pop     {r1}
    bx      r1

@ void SwitchFlashBank(u8 bank): SRAM window = base + bank * 16 (4 KiB units), with the cart's unlock
@ sequence. Interrupts are held off so no handler runs between the register writes. Nothing to do on 64 KiB.
    .thumb_func
flash_bank:
    adr     r1, mode
    ldr     r1, [r1]
    cmp     r1, #0
    beq     9f
    push    {r4, r5, r6}
    ldr     r3, =0x04000208         @ IME
    ldrh    r4, [r3]
    movs    r5, #0
    strh    r5, [r3]
    ldr     r2, =0xD200
    ldr     r5, =0x1500
    ldr     r1, =0x09FE0000
    strh    r2, [r1]
    movs    r1, #1
    lsls    r1, r1, #27             @ 0x08000000
    strh    r5, [r1]
    movs    r6, #1
    lsls    r6, r6, #17             @ 0x20000
    adds    r1, r1, r6
    strh    r2, [r1]                @ 0x08020000
    adds    r1, r1, r6
    strh    r5, [r1]                @ 0x08040000
    ldr     r1, =0x09C00000         @ SRAM window
    lsls    r0, r0, #4
bank_base:
    adds    r0, #0                  @ the game's save offset (4 KiB units), set by the app
    strh    r0, [r1]
    ldr     r1, =0x09FC0000
    strh    r5, [r1]
    strh    r4, [r3]                @ IME back
    pop     {r4, r5, r6}
9:  bx      lr

@ u16 ReadEepromDword(u16 block, u16 *dst): 8 bytes. Returns 0.
    .thumb_func
eeprom_read:
    lsls    r0, r0, #22
    lsrs    r0, r0, #19             @ (block & 0x3FF) * 8
    movs    r2, #0xE0
    lsls    r2, r2, #20
    adds    r2, r2, r0
    adds    r2, #7
    movs    r3, #8
6:  ldrb    r0, [r2]
    strb    r0, [r1]
    subs    r2, #1
    adds    r1, #1
    subs    r3, #1
    bne     6b
    movs    r0, #0
    bx      lr

@ u16 ProgramEepromDword(u16 block, u16 *src[, ...]): 8 bytes. Returns 0.
    .thumb_func
eeprom_write:
    lsls    r0, r0, #22
    lsrs    r0, r0, #19
    movs    r2, #0xE0
    lsls    r2, r2, #20
    adds    r2, r2, r0
    adds    r2, #7
    movs    r3, #8
7:  ldrb    r0, [r1]
    strb    r0, [r2]
    subs    r2, #1
    adds    r1, #1
    subs    r3, #1
    bne     7b
    movs    r0, #0
    bx      lr

    .align 2
mode:       .word   0               @ 0 = FLASH 64 KiB or EEPROM, 1 = FLASH1M (two banks); set by the app
    .pool
