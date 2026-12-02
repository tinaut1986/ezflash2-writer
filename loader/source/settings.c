// Settings block at SRAM offset 0x3F000: "EZ2S", version 1, language, theme (0 light, 1 dark; 0xFF = light),
// checksum of bytes 0-6 at 7.
// The same layout is written by the app when it installs the loader (ezflash2/own_loader.py).
#include "settings.h"
#include "ezcart.h"

#define SRAM ((vu8 *)0x0E000000)
#define WINDOW 0x30                     // SRAM window at 0x30000: unit 63 is at 0xF000 in it
#define AT (SRAM + (SETTINGS_UNIT - WINDOW) * 0x1000)

static u8 checksum(const u8 *b) {
    u8 s = 0;
    for (int i = 0; i < 7; i++) s += b[i];
    return s;
}

int settings_load(int *language, int *dark) {
    u8 b[8];
    ez_reg(EZ_SRAM_WINDOW, WINDOW);
    for (int i = 0; i < 8; i++) b[i] = AT[i];
    ez_reg(EZ_SRAM_WINDOW, 0);
    if (b[0] != 'E' || b[1] != 'Z' || b[2] != '2' || b[3] != 'S' || b[4] != 1 || b[7] != checksum(b)) return 0;
    *language = b[5];
    *dark = b[6] == 1;
    return 1;
}

int settings_save(int language, int dark, int save_units_used) {
    if (save_units_used > SETTINGS_UNIT) return 0;        // the last 4 KiB hold a save
    u8 b[8] = {'E', 'Z', '2', 'S', 1, (u8)language, (u8)(dark ? 1 : 0), 0};
    b[7] = checksum(b);
    ez_reg(EZ_SRAM_WINDOW, WINDOW);
    for (int i = 0; i < 8; i++) AT[i] = b[i];
    int ok = 1;
    for (int i = 0; i < 8; i++) ok &= AT[i] == b[i];
    ez_reg(EZ_SRAM_WINDOW, 0);
    return ok;
}
