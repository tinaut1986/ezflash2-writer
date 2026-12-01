// EZ-Flash II loader: list, menu, A boots the selected game.
// Works as item 0 of the cart (started by the GBA at power-on) and as any other item of the list.
// Free gaps (game code FREE, see ezflash2/gaps.py) are kept for the save offsets but not shown.
#include <gba.h>
#include <stdio.h>
#include <string.h>
#include "list.h"
#include "ezcart.h"

#define CART ((const u8 *)0x08000000)
#define CART_BYTES (32u * 1024 * 1024)
#define ROWS 16                         // menu lines on screen (rows 2-17)

static Item items[MAX_ITEMS];
static int shown[MAX_ITEMS];            // indexes of the items listed in the menu (games, no gaps)

static void draw(int count, int sel, int top) {
    iprintf("\x1b[2J");
    // the console is 30 columns: never print a full 30-char line (it would wrap)
    iprintf("\x1b[0;0H EZ-Flash II - cargador propio");
    iprintf("\x1b[1;0H-----------------------------");
    if (count == 0) {
        iprintf("\x1b[3;0H No hay juegos en la tarjeta.");
        return;
    }
    for (int r = 0; r < ROWS && top + r < count; r++) {
        Item *it = &items[shown[top + r]];
        iprintf("\x1b[%d;0H%c %-19.19s %5luK", r + 2, top + r == sel ? '>' : ' ', it->name, it->size >> 10);
    }
    if (top > 0) iprintf("\x1b[2;28H^");
    if (top + ROWS < count) iprintf("\x1b[17;28Hv");
    Item *it = &items[shown[sel]];
    iprintf("\x1b[19;0H%-12s %-4s sv%3uK@%4luK", it->title, it->code,
            (it->save_units & 0xFF) * 4, it->save_offset * 4);
}

int main(void) {
    irqInit();
    irqEnable(IRQ_VBLANK);
    consoleDemoInit();
    ez_show_cart_start();   // no-op in an emulator; on the cart, shows the list even if we were launched as an item
    int n = list_read(CART, CART_BYTES, items, MAX_ITEMS);
    int count = 0;
    for (int i = 1; i < n; i++)
        if (strcmp(items[i].code, "FREE") != 0)
            shown[count++] = i;
    int sel = 0, top = 0;
    draw(count, sel, top);
    // The A press that started us (from another loader) may still be held: wait until every key is released,
    // otherwise it would count as a new press and boot the first game straight away.
    do {
        VBlankIntrWait();
        scanKeys();
    } while (keysHeld());
    for (;;) {
        VBlankIntrWait();
        scanKeys();
        u16 k = keysDown();
        int old = sel;
        if ((k & KEY_DOWN) && sel + 1 < count) sel++;
        if ((k & KEY_UP) && sel > 0) sel--;
        if ((k & KEY_RIGHT) && count) sel = sel + ROWS < count ? sel + ROWS : count - 1;
        if ((k & KEY_LEFT)) sel = sel > ROWS ? sel - ROWS : 0;
        if (sel != old) {
            if (sel < top) top = sel;
            if (sel >= top + ROWS) top = sel - ROWS + 1;
            draw(count, sel, top);
        }
        if ((k & KEY_A) && count) {
            Item *it = &items[shown[sel]];
            iprintf("\x1b[19;0H Arrancando %-17.17s", it->name);
            ez_boot(it->offset, it->save_offset);
        }
    }
}
