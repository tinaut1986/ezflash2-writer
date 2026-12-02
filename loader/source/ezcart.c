#include <gba_base.h>
#include <gba_interrupt.h>
#include <gba_video.h>
#include "ezcart.h"

#define W16(a) (*(vu16 *)(a))

void ez_reg(u32 addr, u16 value) {
    W16(0x09FE0000) = 0xD200;
    W16(0x08000000) = 0x1500;
    W16(0x08020000) = 0xD200;
    W16(0x08040000) = 0x1500;
    W16(addr) = value;
    W16(0x09FC0000) = 0x1500;
}

// When this loader was started as an item of the list, the window points at it: show the whole cart.
void ez_show_cart_start(void) {
    ez_reg(EZ_MODE, 0xD200);
    ez_reg(EZ_ROM_WINDOW, 0);
}

// Point the cart's windows at a game and check that the ROM now shows its code (0xAC). If it does not, the
// windows go back to the list and 0 is returned: a reset now would only start this loader again.
int ez_open_game(u32 cart_offset, u32 save_offset_4k, const char *code, char seen[5]) {
    ez_reg(EZ_MODE, 0xD200);
    ez_reg(EZ_SRAM_WINDOW, (u16)save_offset_4k);
    ez_reg(EZ_ROM_WINDOW, (u16)(cart_offset >> 15));
    int ok = 1;
    for (int i = 0; i < 4; i++) {
        seen[i] = *(vu8 *)(0x080000AC + i);
        if (seen[i] != code[i]) ok = 0;
    }
    seen[4] = 0;
    for (int i = 0; i < 4; i++)
        if ((u8)seen[i] < 0x20 || (u8)seen[i] > 0x7E) seen[i] = '?';
    if (!ok) {
        ez_reg(EZ_ROM_WINDOW, 0);
        ez_reg(EZ_SRAM_WINDOW, 0);
    }
    return ok;
}

void ez_boot(u32 cart_offset, u32 save_offset_4k) {
    REG_IME = 0;
    REG_IE = 0;
    REG_DISPCNT = LCDC_OFF;
    *(vu16 *)0x04000050 = 0;         // the menu's fade (BLDCNT/BLDY): a game that never sets them
    *(vu16 *)0x04000054 = 0;         // would start with a dark screen
    ez_reg(EZ_MODE, 0xD200);
    ez_reg(EZ_SRAM_WINDOW, (u16)save_offset_4k);
    ez_reg(EZ_ROM_WINDOW, (u16)(cart_offset >> 15));
    *(vu8 *)0x03007FFA = 0;          // BIOS SoftReset returns to the cart (0x08000000)
    __asm__ volatile("swi 0x00");    // SoftReset
    for (;;) {}
}
