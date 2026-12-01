// EZ-Flash II loader list (see docs/protocol.md and docs/ezloader-notes.md)
#pragma once
#include <gba_types.h>

#define MAX_ITEMS 64
#define NAME_LEN  31

typedef struct {
    u32 offset;          // byte offset on the cart
    u32 size;            // bytes
    u16 save_units;      // 0xBA, 4 KiB units
    u8  save_type;       // 0xBC
    u32 save_offset;     // running sum of earlier save_units (4 KiB units)
    char title[13];
    char code[5];
    char name[NAME_LEN + 1];
} Item;

int list_read(const u8 *cart, u32 cart_bytes, Item *items, int max);
