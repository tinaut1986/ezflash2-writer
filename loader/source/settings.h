// The loader's own settings (language, theme and list order), kept in the last 4 KiB of the cart's SRAM
// (offset 0x3F000). The app reserves that block: saves never go past 252 KiB (ezflash2/addgame.py SRAM_UNITS).
// On a cart whose saves already reach it, nothing is written there.
#pragma once
#include <gba_types.h>

#define SETTINGS_UNIT 63                // in 4 KiB units

int settings_load(int *language, int *dark, int *sorted);   // 1 if a valid settings block was found
int settings_save(int language, int dark, int sorted, int save_units_used);   // 1 if written (0: a save uses the block)
