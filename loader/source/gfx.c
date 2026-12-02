#include <gba.h>
#include "gfx.h"

// The loader runs from EWRAM, a 16-bit bus with wait states, as Thumb code. The drawing routines below (every
// pixel of the anti-aliased text and the rounded boxes goes through them) run from IWRAM as ARM code instead,
// several times faster: a full redraw (theme, language) then fits in a frame or two.
#define FAST __attribute__((section(".iwram"), target("arm"), noinline))

#define VRAM_FB ((u16 *)0x06000000)
// Everything is drawn into this hidden copy of the screen (EWRAM: the loader runs from there anyway) and
// gfx_present() copies the rows that changed to the screen, so a redraw is never seen half done.
static u16 back[SCREEN_W * SCREEN_H] __attribute__((section(".sbss")));
#define FB back
static int dirty_y0 = SCREEN_H, dirty_y1 = 0;     // rows changed since the last present
static int clip_y0 = 0, clip_y1 = SCREEN_H;       // rows that can be drawn on

static inline void dirty(int y0, int y1) {
    if (y0 < dirty_y0) dirty_y0 = y0 < 0 ? 0 : y0;
    if (y1 > dirty_y1) dirty_y1 = y1 > SCREEN_H ? SCREEN_H : y1;
}
#define REG_BLD_CNT (*(vu16 *)0x04000050)
#define REG_BLD_Y   (*(vu16 *)0x04000054)
#define RADIUS 5

static u16 bg_row[SCREEN_H][4];          // per row, one colour per x % 4 (ordered dither)
static u8 corner[RADIUS][RADIUS];          // coverage 0-16 of the top-left corner pixels
static const u8 level_alpha[4] = {0, 6, 11, 16};

static inline u16 blend(u16 d, u16 s, int a) {
    int na = 16 - a;
    int r = ((d & 31) * na + (s & 31) * a) >> 4;
    int g = (((d >> 5) & 31) * na + ((s >> 5) & 31) * a) >> 4;
    int b = (((d >> 10) & 31) * na + ((s >> 10) & 31) * a) >> 4;
    return r | g << 5 | b << 10;
}

static inline void plot(int x, int y, u16 c, int a) {
    if ((unsigned)x >= SCREEN_W || y < clip_y0 || y >= clip_y1 || a <= 0) return;
    dirty(y, y + 1);
    u16 *p = &FB[y * SCREEN_W + x];
    *p = a >= 16 ? c : blend(*p, c, a);
}

// coverage 0-16 of pixel (px, py) by a circle of radius r centred at (cx, cy), all in 1/8 pixel units
FAST static int coverage(int px, int py, int cx, int cy, int r) {
    int n = 0;
    for (int sy = 0; sy < 4; sy++)
        for (int sx = 0; sx < 4; sx++) {
            int dx = px + 1 + 2 * sx - cx, dy = py + 1 + 2 * sy - cy;
            if (dx * dx + dy * dy <= r * r) n++;
        }
    return n;
}

void gfx_init(void) {
    REG_BLD_Y = 16;                        // fully faded while the first screen is drawn
    gfx_theme(0);
    SetMode(MODE_3 | BG2_ON);
    for (int j = 0; j < RADIUS; j++)
        for (int i = 0; i < RADIUS; i++)
            corner[j][i] = coverage(8 * i, 8 * j, 8 * RADIUS, 8 * RADIUS, 8 * RADIUS);
}

// Light: the GBA screen has no backlight, so the menu is dark text on near white, white at the top to a pale
// blue-grey at the bottom, fading from and to white. Dark (for backlit screens): deep blue-grey, fading from and
// to black. 15-bit colour has few shades in a gradient this soft, so it is dithered with a 4x4 Bayer matrix
// (8-bit channels, +0-7 before dropping the low 3 bits).
void gfx_theme(int dark) {
    static const u8 bayer[4][4] = {{0, 4, 1, 5}, {6, 2, 7, 3}, {1, 5, 0, 4}, {7, 3, 6, 2}};
    static const u8 grad[2][2][3] = {{{244, 246, 248}, {212, 220, 234}}, {{36, 40, 50}, {18, 20, 26}}};
    const u8 *a = grad[dark][0], *b = grad[dark][1];
    for (int y = 0; y < SCREEN_H; y++) {
        int c[3];
        for (int k = 0; k < 3; k++) c[k] = a[k] + (b[k] - a[k]) * y / (SCREEN_H - 1);
        for (int x = 0; x < 4; x++) {
            int d = bayer[y & 3][x];
            bg_row[y][x] = RGB(c[0] + d, c[1] + d, c[2] + d);
        }
    }
    REG_BLD_CNT = 0x04 | 0x20 | (dark ? 0xC0 : 0x80);  // BG2 and the backdrop: darken or lighten
}

FAST void gfx_bg(int x, int y, int w, int h) {
    if (y < clip_y0) { h -= clip_y0 - y; y = clip_y0; }
    if (y + h > clip_y1) h = clip_y1 - y;
    if (h <= 0) return;
    dirty(y, y + h);
    for (int yy = y; yy < y + h; yy++) {
        const u16 *c = bg_row[yy];
        u16 *p = &FB[yy * SCREEN_W];
        for (int i = x; i < x + w; i++) p[i] = c[i & 3];
    }
}

FAST void gfx_rect(int x, int y, int w, int h, u16 c) {
    if (y < clip_y0) { h -= clip_y0 - y; y = clip_y0; }
    if (y + h > clip_y1) h = clip_y1 - y;
    if (h <= 0) return;
    dirty(y, y + h);
    for (int yy = y; yy < y + h; yy++) {
        u16 *p = &FB[yy * SCREEN_W + x];
        for (int i = 0; i < w; i++) p[i] = c;
    }
}

FAST void gfx_tint(int x, int y, int w, int h, u16 c, int a) {
    for (int yy = y; yy < y + h; yy++)
        for (int xx = x; xx < x + w; xx++) plot(xx, yy, c, a);
}

FAST void gfx_round(int x, int y, int w, int h, u16 c) {
    gfx_rect(x + RADIUS, y, w - 2 * RADIUS, h, c);
    gfx_rect(x, y + RADIUS, RADIUS, h - 2 * RADIUS, c);
    gfx_rect(x + w - RADIUS, y + RADIUS, RADIUS, h - 2 * RADIUS, c);
    for (int j = 0; j < RADIUS; j++)
        for (int i = 0; i < RADIUS; i++) {
            int a = corner[j][i];
            plot(x + i, y + j, c, a);
            plot(x + w - 1 - i, y + j, c, a);
            plot(x + i, y + h - 1 - j, c, a);
            plot(x + w - 1 - i, y + h - 1 - j, c, a);
        }
}

FAST void gfx_circle(int cx, int cy, int r, u16 c) {
    for (int y = cy - r; y <= cy + r; y++)
        for (int x = cx - r; x <= cx + r; x++)
            plot(x, y, c, coverage(8 * x, 8 * y, 8 * cx + 4, 8 * cy + 4, 8 * r + 4));
}

FAST void gfx_hfade(int x, int y, int w, u16 c) {
    for (int i = 0; i < w; i++) plot(x + i, y, c, 16 - i * 16 / w);
}

FAST static const Glyph *glyph(const Font *f, char ch) {
    u8 k = font_map[(u8)ch];
    return k == 0xFF ? &f->g[font_map['?']] : &f->g[k];
}

FAST int gfx_text_w(const Font *f, const char *s) {
    int w = 0;
    while (*s) w += glyph(f, *s++)->adv;
    return w;
}

FAST static int draw_char(const Font *f, int x, int y, char ch, u16 c) {
    const Glyph *g = glyph(f, ch);
    const u8 *b = f->bits + g->off;
    int n = 0;
    for (int yy = 0; yy < f->height; yy++)
        for (int xx = 0; xx < g->w; xx++, n++) {
            int v = (b[n >> 2] >> ((n & 3) * 2)) & 3;
            if (v) plot(x + xx, y + yy, c, level_alpha[v]);
        }
    return x + g->adv;
}

FAST int gfx_text(const Font *f, int x, int y, const char *s, u16 c, int max_x) {
    if (x + gfx_text_w(f, s) <= max_x) {
        while (*s) x = draw_char(f, x, y, *s++, c);
        return x;
    }
    int dots = gfx_text_w(f, "...");
    while (*s && x + glyph(f, *s)->adv + dots <= max_x) x = draw_char(f, x, y, *s++, c);
    for (int i = 0; i < 3; i++) x = draw_char(f, x, y, '.', c);
    return x;
}

void gfx_clip(int y0, int y1) {
    clip_y0 = y0 < 0 ? 0 : y0;
    clip_y1 = y1 > SCREEN_H ? SCREEN_H : y1;
}

void gfx_present(void) {
    if (dirty_y0 >= dirty_y1) return;
    int n = (dirty_y1 - dirty_y0) * SCREEN_W / 2;      // 32-bit words
    DMA3COPY(&back[dirty_y0 * SCREEN_W], &VRAM_FB[dirty_y0 * SCREEN_W], DMA32 | DMA_IMMEDIATE | n);
    dirty_y0 = SCREEN_H;
    dirty_y1 = 0;
}

void gfx_fade_in(void) {
    gfx_present();
    for (int k = 16; k >= 0; k -= 2) {
        VBlankIntrWait();
        REG_BLD_Y = k;
    }
}

void gfx_fade_out(void) {
    gfx_present();
    for (int k = 0; k <= 16; k += 2) {
        VBlankIntrWait();
        REG_BLD_Y = k;
    }
}
