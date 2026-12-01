// EZ-Flash II loader: list, menu, A boots the selected game.
// Works as item 0 of the cart (started by the GBA at power-on) and as any other item of the list.
// Free gaps (game code FREE, see ezflash2/gaps.py) are kept for the save offsets but not shown.
// Drawn on the mode 3 framebuffer (gfx.c); no stdio, so the whole loader stays small.
#include <gba.h>
#include <string.h>
#include "list.h"
#include "ezcart.h"
#include "gfx.h"

#define CART ((const u8 *)0x08000000)
#define CART_BYTES (32u * 1024 * 1024)

#define HEADER_H 22
#define LIST_Y   27
#define ROW_H    16
#define ROWS     7                      // rows 27-138
#define BOX_X    6
#define BOX_W    222
#define BAR_X    233                    // scroll bar
#define FOOT_Y   143

#define C_TEXT   RGB(20, 24, 40)
#define C_DIM    RGB(78, 86, 110)
#define C_WHITE  RGB(255, 255, 255)
#define C_ACCENT RGB(26, 82, 200)
#define C_TITLE  RGB(16, 50, 140)
#define C_SEL2   RGB(214, 226, 255)     // secondary text on the selection

static Item items[MAX_ITEMS];
static int shown[MAX_ITEMS];            // indexes of the items listed in the menu (games, no gaps)
static int count, sel, top;

// --- small text helpers (no printf) ----------------------------------------------------------
static char *put_u(char *p, u32 v) {
    char t[10];
    int n = 0;
    do t[n++] = '0' + v % 10; while (v /= 10);
    while (n) *p++ = t[--n];
    *p = 0;
    return p;
}

static char *put_s(char *p, const char *s) {
    while (*s) *p++ = *s++;
    *p = 0;
    return p;
}

static void size_text(char *p, u32 bytes) {
    if (bytes >= 1024 * 1024) {
        u32 tenths = (bytes / 1024) * 10 / 1024;
        p = put_u(p, tenths / 10);
        *p++ = ',';
        p = put_u(p, tenths % 10);
        put_s(p, " MB");
    } else {
        put_s(put_u(p, bytes >> 10), " KB");
    }
}

static int text_y(const Font *f, int y, int h) { return y + (h - f->height) / 2; }

// --- screen parts ----------------------------------------------------------------------------
static void draw_header(void) {
    gfx_bg(0, 0, SCREEN_W, HEADER_H);
    gfx_text(&font_title, 10, text_y(&font_title, 0, HEADER_H), "EZ-Flash II", C_TITLE, 140);
    if (count) {
        char t[16], *p = put_u(t, sel + 1);
        p = put_s(p, " / ");
        put_u(p, count);
        int w = gfx_text_w(&font_small, t);
        gfx_text(&font_small, 230 - w, text_y(&font_small, 1, HEADER_H), t, C_DIM, 236);
    }
    gfx_hfade(0, HEADER_H, SCREEN_W, C_ACCENT);
}

static void draw_row(int i) {
    int y = LIST_Y + (i - top) * ROW_H;
    gfx_bg(0, y, BAR_X - 1, ROW_H);
    if (i >= count) return;
    Item *it = &items[shown[i]];
    int on = i == sel;
    char size[16];
    size_text(size, it->size);
    if (on) gfx_round(BOX_X, y, BOX_W, ROW_H - 1, C_ACCENT);
    int sw = gfx_text_w(&font_small, size);
    int sx = BOX_X + BOX_W - 8 - sw;
    gfx_text(&font_small, sx, text_y(&font_small, y + 1, ROW_H - 1), size, on ? C_SEL2 : C_DIM, SCREEN_W);
    const Font *f = on ? &font_bold : &font_body;
    gfx_text(f, BOX_X + 8, text_y(f, y, ROW_H - 1), it->name, on ? C_WHITE : C_TEXT, sx - 8);
}

static void draw_bar(void) {
    gfx_bg(BAR_X - 1, LIST_Y, SCREEN_W - BAR_X + 1, ROWS * ROW_H);
    if (count <= ROWS) return;
    int h = ROWS * ROW_H - 2;
    int th = h * ROWS / count;
    if (th < 8) th = 8;
    int ty = LIST_Y + 1 + (h - th) * top / (count - ROWS);
    gfx_tint(BAR_X, LIST_Y + 1, 3, h, C_TEXT, 3);
    gfx_rect(BAR_X, ty, 3, th, C_DIM);
}

static void draw_list(void) {
    for (int i = top; i < top + ROWS; i++) draw_row(i);
    draw_bar();
}

static void draw_footer(const char *busy) {
    gfx_bg(0, FOOT_Y - 3, SCREEN_W, SCREEN_H - FOOT_Y + 3);
    gfx_tint(8, FOOT_Y - 2, SCREEN_W - 16, 1, C_TEXT, 4);
    int ty = text_y(&font_body, FOOT_Y, SCREEN_H - FOOT_Y);
    if (busy) {
        gfx_text(&font_body, 10, ty, busy, C_TEXT, SCREEN_W - 10);
        return;
    }
    if (!count) return;
    Item *it = &items[shown[sel]];
    char t[24];
    u32 save_kb = (it->save_units & 0xFF) * 4;
    if (save_kb) {
        char *p = put_s(t, "Partida: ");
        size_text(p, save_kb * 1024);
    } else {
        put_s(t, "Sin partida");
    }
    gfx_text(&font_small, 10, text_y(&font_small, FOOT_Y + 1, SCREEN_H - FOOT_Y), t, C_DIM, 140);
    // "(A) Jugar" on the right
    int w = gfx_text_w(&font_body, "Jugar");
    int x = SCREEN_W - 10 - w;
    gfx_text(&font_body, x, ty, "Jugar", C_TEXT, SCREEN_W);
    int cy = FOOT_Y + (SCREEN_H - FOOT_Y) / 2 - 1, cx = x - 11;
    gfx_circle(cx, cy, 6, C_ACCENT);
    int aw = gfx_text_w(&font_bold, "A");
    gfx_text(&font_bold, cx - aw / 2 + 1, text_y(&font_bold, cy - 6, 13), "A", C_WHITE, SCREEN_W);
}

static void draw_all(void) {
    draw_header();
    if (count) {
        draw_list();
    } else {
        gfx_bg(0, LIST_Y, SCREEN_W, ROWS * ROW_H);
        const char *m = "No hay juegos en la tarjeta.";
        gfx_text(&font_body, (SCREEN_W - gfx_text_w(&font_body, m)) / 2, 70, m, C_DIM, SCREEN_W);
    }
    draw_footer(0);
}

static void move_to(int n) {
    if (n < 0) n = 0;
    if (n > count - 1) n = count - 1;
    if (n == sel) return;
    int old = sel, old_top = top;
    sel = n;
    if (sel < top) top = sel;
    if (sel >= top + ROWS) top = sel - ROWS + 1;
    if (top != old_top) {
        draw_list();
    } else {
        draw_row(old);
        draw_row(sel);
    }
    draw_header();
    draw_footer(0);
}

int main(void) {
    irqInit();
    irqEnable(IRQ_VBLANK);
    ez_show_cart_start();   // no-op in an emulator; on the cart, shows the list even if we were launched as an item
    gfx_init();
    int n = list_read(CART, CART_BYTES, items, MAX_ITEMS);
    for (int i = 1; i < n; i++)
        if (strcmp(items[i].code, "FREE") != 0)
            shown[count++] = i;
    draw_all();
    gfx_fade_in();
    // The A press that started us (from another loader) may still be held: wait until every key is released,
    // otherwise it would count as a new press and boot the first game straight away.
    do {
        VBlankIntrWait();
        scanKeys();
    } while (keysHeld());
    setRepeat(14, 4);
    for (;;) {
        VBlankIntrWait();
        scanKeys();
        u16 k = keysDownRepeat();
        if (!count) continue;
        if (k & KEY_DOWN) move_to(sel + 1 < count ? sel + 1 : 0);          // wraps around
        else if (k & KEY_UP) move_to(sel > 0 ? sel - 1 : count - 1);
        else if (k & KEY_RIGHT) move_to(sel + ROWS);
        else if (k & KEY_LEFT) move_to(sel - ROWS);
        if (keysDown() & KEY_A) {
            Item *it = &items[shown[sel]];
            char t[48];
            put_s(put_s(t, "Cargando "), it->name);
            draw_footer(t);
            gfx_fade_out();
            ez_boot(it->offset, it->save_offset);
        }
    }
}
