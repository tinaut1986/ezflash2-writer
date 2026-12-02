// Minimal drawing for the mode 3 screen (240x160, 15-bit colour), into a hidden copy shown with gfx_present(): gradient background, rounded boxes,
// anti-aliased text. Everything blends onto what is already on screen, so redrawing a region means
// gfx_bg() over it first, then its contents.
#pragma once
#include <gba_types.h>
#include "font.h"

#define SCREEN_W 240
#define SCREEN_H 160
#define GFX_IWRAM __attribute__((long_call))   // in IWRAM (gfx.c FAST): out of reach of a plain BL
#define RGB(r, g, b) ((u16)(((r) >> 3) | (((g) >> 3) << 5) | (((b) >> 3) << 10)))

void gfx_init(void);                                         // mode 3, screen faded out until gfx_fade_in
void gfx_theme(int dark);                                    // background and fade of the light or dark theme
GFX_IWRAM void gfx_bg(int x, int y, int w, int h);                     // background gradient
GFX_IWRAM void gfx_rect(int x, int y, int w, int h, u16 c);
GFX_IWRAM void gfx_tint(int x, int y, int w, int h, u16 c, int a);     // blend c over the region, a = 0-16
GFX_IWRAM void gfx_round(int x, int y, int w, int h, u16 c);           // filled box with anti-aliased round corners
GFX_IWRAM void gfx_circle(int cx, int cy, int r, u16 c);               // anti-aliased filled circle
GFX_IWRAM void gfx_hfade(int x, int y, int w, u16 c);                  // 1 px line fading from c to nothing
GFX_IWRAM int gfx_text_w(const Font *f, const char *s);
// Draws s with its top at y; never past max_x (cut with "..."). Returns the x after the text.
GFX_IWRAM int gfx_text(const Font *f, int x, int y, const char *s, u16 c, int max_x);
void gfx_clip(int y0, int y1);                               // only rows y0..y1-1 are drawn (gfx_clip(0, SCREEN_H) undoes it)
void gfx_present(void);                                      // copy what changed to the screen
void gfx_fade_in(void);
void gfx_fade_out(void);
