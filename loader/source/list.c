#include <string.h>
#include "list.h"

#define BLOCK 0x8000
#define NAME_TABLE 0xFA00
#define NAME_TABLE_END 0x10000

static void copy_ascii(char *dst, const u8 *src, int n) {
    int i;
    for (i = 0; i < n && src[i] >= 0x20 && src[i] < 0x7F; i++) dst[i] = src[i];
    dst[i] = 0;
}

int list_read(const u8 *cart, u32 cart_bytes, Item *items, int max) {
    int n = 0;
    u32 off = 0, save = 0;
    while (n < max && off + 0xC0 <= cart_bytes) {
        const u8 *h = cart + off;
        if (h[0xB2] != 0x96) break;
        Item *it = &items[n];
        it->offset = off;
        it->size = (h[0xB8] | h[0xB9] << 8) * BLOCK;
        it->save_units = h[0xBA] | h[0xBB] << 8;
        it->save_type = h[0xBC];
        it->save_offset = save;
        copy_ascii(it->title, h + 0xA0, 12);
        copy_ascii(it->code, h + 0xAC, 4);
        strcpy(it->name, it->title);
        save += it->save_units & 0xFF;
        n++;
        if (h[0xBE] != 0xCE || it->size == 0) break;
        off += it->size;
    }
    // menu names: records 0x18 len text, one per game (item 0 is the loader itself)
    const u8 *t = cart + NAME_TABLE;
    for (int i = 1; i < n && t + 2 <= cart + NAME_TABLE_END && t[0] == 0x18; i++) {
        int len = t[1] > NAME_LEN ? NAME_LEN : t[1];
        copy_ascii(items[i].name, t + 2, len);
        t += 2 + t[1];
    }
    return n;
}
