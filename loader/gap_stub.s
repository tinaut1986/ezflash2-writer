@ Program at 0xC0 of a free gap item in the EZLoader list (see ezflash2/gaps.py).
@ If the gap is chosen in the menu, the EZLoader maps it at 0x08000000 and starts it: this code puts the
@ cart's ROM and SRAM windows back to 0 and soft-resets, which starts the EZLoader again.
@ The window change moves the ROM under the CPU, so the part that does it runs from IWRAM.
@ Position independent (adr / pc-relative literals only). Build: python tools/build_gap_stub.py

    .arm
    .section .text
    .global _start
_start:
    mov     r0, #0x04000000
    mov     r1, #0
    add     r2, r0, #0x200
    strh    r1, [r2, #8]            @ IME = 0
    strh    r1, [r2]                @ IE = 0
    mov     r2, #0x80
    strh    r2, [r0]                @ DISPCNT: forced blank
    adr     r1, reset_code
    adr     r2, reset_end
    mov     r3, #0x03000000
copy:
    ldr     r4, [r1], #4
    str     r4, [r3], #4
    cmp     r1, r2
    blo     copy
    mov     r3, #0x03000000
    bx      r3

reset_code:                         @ runs at 0x03000000
    ldr     r0, l_mode
    ldr     r1, l_d200
    bl      ez_reg                  @ normal mode
    ldr     r0, l_sram
    mov     r1, #0
    bl      ez_reg                  @ SRAM window 0
    ldr     r0, l_rom
    mov     r1, #0
    bl      ez_reg                  @ ROM window 0: the EZLoader is at 0x08000000 again
    mov     r0, #0x03000000
    add     r0, r0, #0x7F00
    mov     r1, #0
    strb    r1, [r0, #0xFA]         @ 0x03007FFA = 0: SoftReset returns to the cart
    swi     0x000000                @ SoftReset
1:  b       1b

ez_reg:                             @ r0 = register, r1 = value (unlock sequence of the EZLoader)
    ldr     r2, l_fe
    ldr     r3, l_d200
    strh    r3, [r2]
    mov     r2, #0x08000000
    ldr     r3, l_1500
    strh    r3, [r2]
    ldr     r2, l_0802
    ldr     r3, l_d200
    strh    r3, [r2]
    ldr     r2, l_0804
    ldr     r3, l_1500
    strh    r3, [r2]
    strh    r1, [r0]
    ldr     r2, l_fc
    ldr     r3, l_1500
    strh    r3, [r2]
    bx      lr

l_mode: .word 0x09C40000
l_sram: .word 0x09C00000
l_rom:  .word 0x09880000
l_fe:   .word 0x09FE0000
l_0802: .word 0x08020000
l_0804: .word 0x08040000
l_fc:   .word 0x09FC0000
l_d200: .word 0xD200
l_1500: .word 0x1500
reset_end:
