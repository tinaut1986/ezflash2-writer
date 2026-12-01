// EZ-Flash II loader, prototype 1: list, menu, A boots the selected game.
#include <gba.h>
#include <stdio.h>
#include "list.h"
#include "ezcart.h"

#define CART ((const u8 *)0x08000000)
#define CART_BYTES (32u * 1024 * 1024)

static Item items[MAX_ITEMS];

static void draw(int n, int sel) {
    iprintf("\x1b[2J");
    // the console is 30 columns: never print a full 30-char line (it would wrap)
    iprintf("\x1b[0;0H EZ-Flash II - cargador propio");
    iprintf("\x1b[1;0H-----------------------------");
    for (int i = 1; i < n && i < 17; i++) {
        Item *it = &items[i];
        iprintf("\x1b[%d;0H%c %-19.19s %5luK", i + 1, i == sel ? '>' : ' ', it->name, it->size >> 10);
    }
    if (sel > 0 && sel < n) {
        Item *it = &items[sel];
        iprintf("\x1b[19;0H%-12s %-4s sv%3uK@%4luK", it->title, it->code,
                (it->save_units & 0xFF) * 4, it->save_offset * 4);
    }
}

int main(void) {
    irqInit();
    irqEnable(IRQ_VBLANK);
    consoleDemoInit();
    ez_show_cart_start();   // no-op in an emulator; on the cart, shows the list even if we were launched as an item
    int n = list_read(CART, CART_BYTES, items, MAX_ITEMS);
    int sel = n > 1 ? 1 : 0;
    draw(n, sel);
    // The A press that started us from the EZLoader may still be held: wait until every key is released,
    // otherwise it would count as a new press and boot the first game straight away.
    do {
        VBlankIntrWait();
        scanKeys();
    } while (keysHeld());
    for (;;) {
        VBlankIntrWait();
        scanKeys();
        u16 k = keysDown();
        if ((k & KEY_DOWN) && sel + 1 < n) draw(n, ++sel);
        if ((k & KEY_UP) && sel > 1) draw(n, --sel);
        if ((k & KEY_A) && sel > 0 && sel < n) {
            iprintf("\x1b[19;0H Arrancando %-17.17s", items[sel].name);
            ez_boot(items[sel].offset, items[sel].save_offset);
        }
    }
}
