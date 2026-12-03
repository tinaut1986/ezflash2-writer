// EZ-Flash II loader: list, menu, A boots the selected game; SELECT opens the settings (date and time on the
// cart's clock, rtc.c; language, lang_data.c; theme; list order, cart or A-Z; kept in the SRAM by settings.c).
// At start-up it warns when the SRAM looks like noise (the cart's battery has run out).
// Works as item 0 of the cart (started by the GBA at power-on) and as any other item of the list.
// Free gaps (game code FREE, see ezflash2/gaps.py) are kept for the save offsets but not shown.
// Drawn into a hidden copy of the mode 3 screen (gfx.c) that gfx_present() shows; no stdio, so the whole
// loader stays small.
#include <gba.h>
#include <string.h>
#include "list.h"
#include "ezcart.h"
#include "gfx.h"
#include "rtc.h"
#include "lang.h"
#include "settings.h"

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

// colours of the current theme (apply_theme)
static u16 C_TEXT, C_DIM, C_WHITE, C_ACCENT, C_TITLE, C_SEL2, C_KEY;
static int dark;                        // 0 light (for the GBA's unlit screen), 1 dark

static void apply_theme(void) {
    gfx_theme(dark);
    C_WHITE = RGB(255, 255, 255);
    C_SEL2 = RGB(214, 226, 255);        // secondary text on the selection
    if (dark) {
        C_TEXT = RGB(226, 230, 240);
        C_DIM = RGB(140, 148, 170);
        C_ACCENT = RGB(52, 112, 230);
        C_TITLE = RGB(130, 175, 255);
        C_KEY = RGB(90, 98, 122);
    } else {
        C_TEXT = RGB(20, 24, 40);
        C_DIM = RGB(78, 86, 110);
        C_ACCENT = RGB(26, 82, 200);
        C_TITLE = RGB(16, 50, 140);
        C_KEY = RGB(110, 118, 140);     // the SELECT key badge
    }
}

int lang = 1;                           // English until the settings say otherwise
static Item items[MAX_ITEMS];
static int shown[MAX_ITEMS];            // indexes of the items listed in the menu (games, no gaps)
static int count, sel, top;
static int n_items;                     // items in the cart's list, loader included
static int sorted = 1;                  // 1: the games in alphabetical order of their menu names (a setting)
static int save_units_used;             // by every item (gaps keep theirs): the settings block is free below 64
static int has_clock;                   // the cart has a clock that gives a valid date
static DateTime now;

// --- the games shown, in cart or alphabetical order --------------------------------------------
static int lower(int c) { return c >= 'A' && c <= 'Z' ? c + 32 : c; }

static int name_before(int a, int b) {  // item a's menu name comes before item b's (case ignored; ties: cart order)
    const char *x = items[a].name, *y = items[b].name;
    for (; *x && lower(*x) == lower(*y); x++, y++) {}
    int d = lower(*x) - lower(*y);
    return d ? d < 0 : a < b;
}

static void build_shown(void) {
    count = 0;
    for (int i = 1; i < n_items; i++)
        if (strcmp(items[i].code, "FREE") != 0) shown[count++] = i;
    if (!sorted) return;
    for (int i = 1; i < count; i++) {   // insertion sort: at most 63 games
        int v = shown[i], j = i;
        for (; j > 0 && name_before(v, shown[j - 1]); j--) shown[j] = shown[j - 1];
        shown[j] = v;
    }
}

// --- the cart's battery ------------------------------------------------------------------------------
// An SRAM whose battery has run out reads as noise: next to no 00 or FF bytes (saves and unused space are
// full of them) and nearly every byte value. The same rule as the app (ezflash2/saves.py looks_random).
#define SRAM_BYTES ((vu8 *)0x0E000000)

static int sram_looks_random(void) {
    static u32 seen[8];                 // one bit per byte value
    u32 blank = 0;
    for (int w = 0; w < 4; w++) {       // 4 windows of 64 KiB (the window register counts 4 KiB units)
        ez_reg(EZ_SRAM_WINDOW, w * 16);
        for (u32 i = 0; i < 0x10000; i++) {
            u8 b = SRAM_BYTES[i];
            blank += b == 0 || b == 0xFF;
            seen[b >> 5] |= 1u << (b & 31);
        }
    }
    ez_reg(EZ_SRAM_WINDOW, 0);
    int values = 0;
    for (int i = 0; i < 8; i++)
        for (u32 m = seen[i]; m; m &= m - 1) values++;
    return blank * 50 < 0x40000 && values > 200;
}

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

static char *put_2(char *p, int v) {    // two digits
    *p++ = '0' + v / 10 % 10;
    *p++ = '0' + v % 10;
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

static void time_text(char *t, const DateTime *d) {     // "13:45"
    char *p = put_2(t, d->hour);
    *p++ = ':';
    put_2(p, d->minute);
}

static int text_y(const Font *f, int y, int h) { return y + (h - f->height) / 2; }

static void wait_frames(int n) {
    while (n--) VBlankIntrWait();
}

// --- parts shared by every screen --------------------------------------------------------------
static void draw_title_bar(const char *title, int with_count) {
    gfx_bg(0, 0, SCREEN_W, HEADER_H);
    gfx_text(&font_title, 10, text_y(&font_title, 0, HEADER_H), title, C_TITLE, 150);
    int right = 230;
    if (with_count && count) {
        char t[16], *p = put_u(t, sel + 1);
        p = put_s(p, " / ");
        put_u(p, count);
        int w = gfx_text_w(&font_small, t);
        gfx_text(&font_small, right - w, text_y(&font_small, 1, HEADER_H), t, C_DIM, 236);
        right -= w + 10;
    }
    if (has_clock) {
        char t[8];
        time_text(t, &now);
        int w = gfx_text_w(&font_bold, t);
        gfx_text(&font_bold, right - w, text_y(&font_bold, 1, HEADER_H), t, C_TEXT, right + 2);
    }
    gfx_hfade(0, HEADER_H, SCREEN_W, C_ACCENT);
}

static void footer_bg(void) {
    gfx_bg(0, FOOT_Y - 3, SCREEN_W, SCREEN_H - FOOT_Y + 3);
    gfx_tint(8, FOOT_Y - 2, SCREEN_W - 16, 1, C_TEXT, 4);
}

static void footer_text(const char *s, u16 c) {
    footer_bg();
    gfx_text(&font_body, 10, text_y(&font_body, FOOT_Y, SCREEN_H - FOOT_Y), s, c, SCREEN_W - 6);
}

// "(A) text" ending at x_end; returns where it starts
static int a_button(int x_end, const char *text) {
    int ty = text_y(&font_body, FOOT_Y, SCREEN_H - FOOT_Y);
    int w = gfx_text_w(&font_body, text);
    int x = x_end - w;
    gfx_text(&font_body, x, ty, text, C_TEXT, SCREEN_W);
    int cy = FOOT_Y + (SCREEN_H - FOOT_Y) / 2 - 1, cx = x - 11;
    gfx_circle(cx, cy, 6, C_ACCENT);
    int aw = gfx_text_w(&font_bold, "A");
    gfx_text(&font_bold, cx - aw / 2 + 1, text_y(&font_bold, cy - 6, 13), "A", C_WHITE, SCREEN_W);
    return cx - 8;
}

// "[SELECT] text" ending at x_end; returns where it starts
static int select_key(int x_end, const char *text) {
    int ty = text_y(&font_small, FOOT_Y + 1, SCREEN_H - FOOT_Y);
    int w = gfx_text_w(&font_small, text);
    int x = x_end - w;
    gfx_text(&font_small, x, ty, text, C_DIM, SCREEN_W);
    int kw = gfx_text_w(&font_small, "SELECT") + 8, kx = x - 4 - kw;
    gfx_round(kx, FOOT_Y + 2, kw, SCREEN_H - FOOT_Y - 5, C_KEY);
    gfx_text(&font_small, kx + 4, ty, "SELECT", C_WHITE, SCREEN_W);
    return kx;
}

// --- the list ----------------------------------------------------------------------------------
static void draw_header(void) { draw_title_bar("EZ-Flash II", 1); }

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
    if (busy) {
        footer_text(busy, C_TEXT);
        return;
    }
    footer_bg();
    int x = count ? a_button(SCREEN_W - 10, L(PLAY)) : SCREEN_W - 4;
    x = select_key(x - 8, L(SETTINGS));
    if (!count) return;
    Item *it = &items[shown[sel]];
    char t[32];
    u32 save_kb = (it->save_units & 0xFF) * 4;
    if (save_kb) size_text(put_s(t, L(SAVE)), save_kb * 1024);
    else put_s(t, L(NO_SAVE));
    gfx_text(&font_small, 10, text_y(&font_small, FOOT_Y + 1, SCREEN_H - FOOT_Y), t, C_DIM, x - 6);
}

static void draw_all(void) {
    draw_header();
    gfx_bg(0, HEADER_H + 1, SCREEN_W, LIST_Y - HEADER_H - 1);    // the strip between the title line and the list
    if (count) {
        draw_list();
    } else {
        gfx_bg(0, LIST_Y, SCREEN_W, ROWS * ROW_H);
        const char *m = L(NO_GAMES);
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

// --- a simple menu screen (settings, languages) --------------------------------------------------
#define MENU_Y 40
#define MENU_H 20
#define LANG_Y 29                       // six languages between the title bar and the footer
#define LANG_H 18

static void draw_menu_row_at(int y, int h, int on, const char *label, const char *value) {
    gfx_bg(0, y, SCREEN_W, h);
    if (on) gfx_round(BOX_X, y + 1, SCREEN_W - 2 * BOX_X, h - 2, C_ACCENT);
    const Font *f = on ? &font_bold : &font_body;
    int vx = SCREEN_W - BOX_X - 8;
    if (value) {
        vx -= gfx_text_w(&font_small, value);
        gfx_text(&font_small, vx, text_y(&font_small, y + 1, h), value, on ? C_SEL2 : C_DIM, SCREEN_W);
    }
    gfx_text(f, BOX_X + 10, text_y(f, y, h), label, on ? C_WHITE : C_TEXT, vx - 8);
}

static void draw_menu_row(int i, int on, const char *label, const char *value) {
    draw_menu_row_at(MENU_Y + i * MENU_H, MENU_H, on, label, value);
}

// --- date and time (the clock editor) -----------------------------------------------------------
#define CLOCK_Y 62
#define FIELD_PAD 4

static void field_text(const DateTime *t, int i, char *out) {
    if (i == 0) put_2(out, t->day);
    else if (i == 1) put_2(out, t->month);
    else if (i == 2) put_u(out, t->year);
    else if (i == 3) put_2(out, t->hour);
    else put_2(out, t->minute);
}

static const char *const seps[5] = {" / ", " / ", "    ", " : ", ""};

static void field_x(const DateTime *t, int *xs, int *ws) {     // the digits have one width: fixed positions
    const Font *f = &font_title;
    char s[6];
    int total = 0;
    for (int i = 0; i < 5; i++) {
        field_text(t, i, s);
        ws[i] = gfx_text_w(f, s);
        total += ws[i] + gfx_text_w(f, seps[i]);
    }
    int x = (SCREEN_W - total) / 2;
    for (int i = 0; i < 5; i++) {
        xs[i] = x;
        x += ws[i] + gfx_text_w(f, seps[i]);
    }
}

// one field: its box (when selected) and its digits shifted by dy (for the rolling change), clipped to the box
static void draw_field(int x, int w, const char *text, int on, int dy) {
    const Font *f = &font_title;
    int by = CLOCK_Y - 3, bh = f->height + 6;
    gfx_clip(by, by + bh);
    gfx_bg(x - FIELD_PAD - 1, by, w + 2 * FIELD_PAD + 2, bh);
    if (on) gfx_round(x - FIELD_PAD, by, w + 2 * FIELD_PAD, bh, C_ACCENT);
    gfx_text(f, x, CLOCK_Y + dy, text, on ? C_WHITE : C_TEXT, SCREEN_W);
    gfx_clip(0, SCREEN_H);
}

static void draw_clock_line(const DateTime *t, int field) {
    int xs[5], ws[5];
    field_x(t, xs, ws);
    gfx_bg(0, CLOCK_Y - 4, SCREEN_W, font_title.height + 8);
    for (int i = 0; i < 5; i++) {
        char s[6];
        field_text(t, i, s);
        draw_field(xs[i], ws[i], s, i == field, 0);
        gfx_text(&font_title, xs[i] + ws[i], CLOCK_Y, seps[i], C_DIM, SCREEN_W);
    }
    static const u8 names[5] = {T_DAY, T_MONTH, T_YEAR, T_HOUR, T_MINUTES};
    const char *name = lang_text[lang][names[field]];
    gfx_bg(0, CLOCK_Y + 22, SCREEN_W, 14);
    gfx_text(&font_small, (SCREEN_W - gfx_text_w(&font_small, name)) / 2, CLOCK_Y + 24, name, C_DIM, SCREEN_W);
}

// the old value slides out and the new one in, like a counter: up = from below, down = from above
static void roll_field(const DateTime *before, const DateTime *after, int field, int dir) {
    int xs[5], ws[5];
    field_x(after, xs, ws);
    char a[6], b[6];
    field_text(before, field, a);
    field_text(after, field, b);
    int h = font_title.height + 4;
    for (int k = 1; k <= 4; k++) {
        int o = h * k / 4;
        // draw the old text at -dir*o and the new one at dir*(h-o): two passes into the same box
        draw_field(xs[field], ws[field], a, 1, -dir * o);
        gfx_clip(CLOCK_Y - 3, CLOCK_Y + font_title.height + 3);
        gfx_text(&font_title, xs[field], CLOCK_Y + dir * (h - o), b, C_WHITE, SCREEN_W);
        gfx_clip(0, SCREEN_H);
        VBlankIntrWait();
        gfx_present();
    }
}

static void draw_clock_screen(const DateTime *t, int field) {
    draw_title_bar(L(DATETIME), 0);
    gfx_bg(0, HEADER_H + 1, SCREEN_W, FOOT_Y - 3 - HEADER_H - 1);
    draw_clock_line(t, field);
    const char *help = L(CLOCK_HELP);
    gfx_text(&font_small, (SCREEN_W - gfx_text_w(&font_small, help)) / 2, 112, help, C_DIM, SCREEN_W);
    footer_text(L(SAVE_BACK), C_TEXT);
}

static void clock_screen(void) {
    DateTime t;
    if (!rtc_read(&t)) {
        t.year = 2026; t.month = 1; t.day = 1; t.hour = 0; t.minute = 0;
    }
    t.second = 0;
    int field = 0;
    draw_clock_screen(&t, field);
    gfx_present();
    for (;;) {
        VBlankIntrWait();
        scanKeys();
        u16 k = keysDownRepeat(), d = keysDown();
        if (d & KEY_B) return;
        if (d & KEY_A) {
            t.second = 0;
            rtc_set(&t);
            rtc_read(&now);
            footer_text(L(TIME_SAVED), C_ACCENT);
            gfx_present();
            wait_frames(45);
            return;
        }
        if (k & (KEY_RIGHT | KEY_LEFT)) {
            field = (field + ((k & KEY_RIGHT) ? 1 : 4)) % 5;
            draw_clock_line(&t, field);
            gfx_present();
            continue;
        }
        int step = (k & KEY_UP) ? 1 : (k & KEY_DOWN) ? -1 : 0;
        if (!step) continue;
        DateTime before = t;
        if (field == 0) t.day += step;
        else if (field == 1) t.month = (t.month + 11 + step) % 12 + 1;
        else if (field == 2) t.year += step;
        else if (field == 3) t.hour = (t.hour + 24 + step) % 24;
        else t.minute = (t.minute + 60 + step) % 60;
        if (t.year < 2000) t.year = 2099;
        if (t.year > 2099) t.year = 2000;
        int dim = rtc_days_in_month(t.year, t.month);
        if (t.day < 1) t.day = dim;
        if (t.day > dim) t.day = field == 0 ? 1 : dim;
        roll_field(&before, &t, field, step);
        draw_clock_line(&t, field);         // a month or year change may also change the day
        gfx_present();
    }
}

// --- language -----------------------------------------------------------------------------------
static void draw_lang_row(int i, int cur) {
    draw_menu_row_at(LANG_Y + i * LANG_H, LANG_H, i == cur, lang_names[i], 0);
}

static void draw_lang_screen(int cur) {
    draw_title_bar(L(LANGUAGE), 0);
    gfx_bg(0, HEADER_H + 1, SCREEN_W, FOOT_Y - 3 - HEADER_H - 1);
    for (int i = 0; i < LANG_COUNT; i++) draw_lang_row(i, cur);
    footer_text(L(CHOOSE_BACK), C_TEXT);
}

static void lang_screen(void) {
    int before = lang, cur = lang;
    draw_lang_screen(cur);
    gfx_present();
    for (;;) {
        VBlankIntrWait();
        scanKeys();
        u16 k = keysDownRepeat(), d = keysDown();
        if (d & KEY_B) {
            lang = before;
            return;
        }
        if (d & KEY_A) {
            int kept = settings_save(lang, dark, sorted, save_units_used);
            footer_text(kept ? L(LANG_SAVED) : L(NOT_KEPT), C_ACCENT);
            gfx_present();
            wait_frames(kept ? 45 : 110);
            return;
        }
        int n = (k & KEY_DOWN) ? 1 : (k & KEY_UP) ? -1 : 0;
        if (!n) continue;
        int old = cur;
        cur = (cur + n + LANG_COUNT) % LANG_COUNT;
        lang = cur;                         // shown in the new language straight away: the title and the footer
        draw_title_bar(L(LANGUAGE), 0);     // change, and of the list only the two rows (the names never change)
        draw_lang_row(old, cur);
        draw_lang_row(cur, cur);
        footer_text(L(CHOOSE_BACK), C_TEXT);
        gfx_present();
    }
}

// --- settings ------------------------------------------------------------------------------------
// one row of the settings list (its value is worked out here)
static void draw_settings_row(int i, int cur) {
    if (i == 0) {
        char when[24];
        if (has_clock) {
            char *p = put_2(when, now.day);
            *p++ = '/';
            p = put_2(p, now.month);
            *p++ = '/';
            p = put_u(p, now.year);
            p = put_s(p, "  ");
            time_text(p, &now);
        } else {
            put_s(when, L(NO_CLOCK));
        }
        draw_menu_row(0, cur == 0, L(DATETIME), when);
    } else if (i == 1) {
        draw_menu_row(1, cur == 1, L(LANGUAGE), lang_names[lang]);
    } else if (i == 2) {
        draw_menu_row(2, cur == 2, L(THEME), dark ? L(DARK) : L(LIGHT));
    } else {
        draw_menu_row(3, cur == 3, L(ORDER), sorted ? L(ORDER_AZ) : L(ORDER_CART));
    }
}

#define SETTINGS_ROWS 4

static void draw_settings(int cur) {
    draw_title_bar(L(SETTINGS), 0);
    gfx_bg(0, HEADER_H + 1, SCREEN_W, FOOT_Y - 3 - HEADER_H - 1);
    for (int i = 0; i < SETTINGS_ROWS; i++) draw_settings_row(i, cur);
    footer_text(L(CHOOSE_BACK), C_TEXT);
}

// the list in the other order, with the same game still selected
static void toggle_order(void) {
    int item = count ? shown[sel] : 0;
    sorted ^= 1;
    build_shown();
    for (int i = 0; i < count; i++)
        if (shown[i] == item) sel = i;
    top = sel < ROWS ? 0 : sel - ROWS + 1;
}

static void settings_screen(void) {
    int cur = has_clock ? 0 : 1;
    draw_settings(cur);
    gfx_present();
    for (;;) {
        VBlankIntrWait();
        scanKeys();
        u16 k = keysDownRepeat(), d = keysDown();
        if (d & (KEY_B | KEY_SELECT)) return;
        if (d & KEY_A) {
            if (cur == 0) {
                clock_screen();
            } else if (cur == 1) {
                lang_screen();
            } else {                            // the theme and the order change straight away and are kept
                if (cur == 2) {
                    dark ^= 1;
                    apply_theme();
                } else {
                    toggle_order();
                }
                if (!settings_save(lang, dark, sorted, save_units_used)) {
                    draw_settings(cur);
                    footer_text(L(NOT_KEPT), C_ACCENT);
                    gfx_present();
                    wait_frames(110);
                }
            }
            draw_settings(cur);
            gfx_present();
            continue;
        }
        int n = (k & KEY_DOWN) ? 1 : (k & KEY_UP) ? -1 : 0;
        if (n) {
            int first = has_clock ? 0 : 1;      // no clock: the date row cannot be chosen
            int old = cur;
            cur += n;
            if (cur > SETTINGS_ROWS - 1) cur = first;
            if (cur < first) cur = SETTINGS_ROWS - 1;
            draw_settings_row(old, cur);        // like the game list: only the two rows that change
            draw_settings_row(cur, cur);
            gfx_present();
        }
    }
}

// --- the flat battery notice, once at start-up ---------------------------------------------------------
static void battery_notice(void) {
    draw_title_bar("EZ-Flash II", 0);
    gfx_bg(0, HEADER_H + 1, SCREEN_W, FOOT_Y - 3 - HEADER_H - 1);
    int x = BOX_X + 4, y = 36, w = SCREEN_W - 2 * x, h = 94;
    gfx_round(x, y, w, h, C_ACCENT);
    gfx_bg(x + 2, y + 2, w - 4, h - 4);
    gfx_tint(x + 2, y + 2, w - 4, h - 4, C_ACCENT, 2);
    const char *t = L(BATTERY_TITLE);
    gfx_text(&font_title, (SCREEN_W - gfx_text_w(&font_title, t)) / 2, y + 10, t, C_TITLE, x + w - 4);
    const char *lines[3] = {L(BATTERY_1), L(BATTERY_2), L(BATTERY_3)};
    for (int i = 0; i < 3; i++)
        gfx_text(&font_body, (SCREEN_W - gfx_text_w(&font_body, lines[i])) / 2, y + 38 + i * 16, lines[i], C_TEXT,
                 x + w - 4);
    footer_text(L(OK_KEY), C_TEXT);
    gfx_present();
    for (;;) {
        VBlankIntrWait();
        scanKeys();
        if (keysDown() & (KEY_A | KEY_B | KEY_START)) return;
    }
}

int main(void) {
    irqInit();
    irqEnable(IRQ_VBLANK);
    ez_show_cart_start();   // no-op in an emulator; on the cart, shows the list even if we were launched as an item
    gfx_init();
    int stored, stored_dark, stored_sorted;
    if (settings_load(&stored, &stored_dark, &stored_sorted)) {
        if (stored >= 0 && stored < LANG_COUNT) lang = stored;
        dark = stored_dark;
        sorted = stored_sorted;
    }
    apply_theme();
    has_clock = rtc_read(&now);
    n_items = list_read(CART, CART_BYTES, items, MAX_ITEMS);
    for (int i = 1; i < n_items; i++) save_units_used += items[i].save_units & 0xFF;
    build_shown();
    int flat = sram_looks_random();
    draw_all();
    gfx_fade_in();
    // The A press that started us (from another loader) may still be held: wait until every key is released,
    // otherwise it would count as a new press and boot the first game straight away.
    do {
        VBlankIntrWait();
        scanKeys();
    } while (keysHeld());
    if (flat) {
        battery_notice();
        draw_all();
        gfx_present();
    }
    setRepeat(14, 4);
    for (int frame = 0;; frame++) {
        VBlankIntrWait();
        scanKeys();
        // read once a frame: keysDown() empties what it returns, so a second call sees nothing (that hid A)
        u16 k = keysDownRepeat(), d = keysDown();
        if (has_clock && frame % 60 == 0) {         // the time in the header, once a second
            int minute = now.minute;
            if (rtc_read(&now) && now.minute != minute) draw_header();
        }
        if (d & KEY_SELECT) {
            settings_screen();
            draw_all();
            gfx_present();
            continue;
        }
        if (count) {
            if (k & KEY_DOWN) move_to(sel + 1 < count ? sel + 1 : 0);          // wraps around
            else if (k & KEY_UP) move_to(sel > 0 ? sel - 1 : count - 1);
            else if (k & KEY_RIGHT) move_to(sel + ROWS);
            else if (k & KEY_LEFT) move_to(sel - ROWS);
            if (d & KEY_A) {
                Item *it = &items[shown[sel]];
                char t[48];
                put_s(put_s(t, L(LOADING)), it->name);
                draw_footer(t);
                gfx_fade_out();
                char seen[5];
                if (ez_open_game(it->offset, it->save_offset, it->code, seen))
                    ez_boot(it->offset, it->save_offset);
                // the cart did not switch to the game: say so instead of resetting into this menu again
                put_s(put_s(put_s(put_s(t, L(NOT_OPENED)), it->code), " / "), seen);
                footer_text(t, C_ACCENT);
                gfx_fade_in();
            }
        }
        gfx_present();
    }
}
