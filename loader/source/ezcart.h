// EZ-Flash II registers, as used by the original EZLoader and EZClient (see docs/ezloader-notes.md).
// All of this runs from EWRAM: the ROM window moves under the CPU when 0x09880000 changes.
#pragma once
#include <gba_types.h>

#define EZ_ROM_WINDOW  0x09880000u  // cart offset shown at 0x08000000, in 32 KiB units
#define EZ_SRAM_WINDOW 0x09C00000u  // SRAM offset shown at 0x0E000000, in 4 KiB units
#define EZ_MODE        0x09C40000u  // 0x1500 flash write access, 0xD200 normal

void ez_reg(u32 addr, u16 value);
void ez_show_cart_start(void);
int ez_open_game(u32 cart_offset, u32 save_offset_4k, const char *code, char seen[5]);
void ez_boot(u32 cart_offset, u32 save_offset_4k) __attribute__((noreturn));
