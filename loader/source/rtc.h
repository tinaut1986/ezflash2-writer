// The cart's real-time clock (Seiko S-3511 protocol on the GBA cart GPIO port at 0x080000C4), the one games
// such as Pokemon Ruby/Sapphire/Emerald read. The app does the same from the writer (ezflash2/rtc.py).
#pragma once
#include <gba_types.h>

typedef struct {
    int year, month, day, hour, minute, second;   // year 2000-2099
} DateTime;

int rtc_present(void);                  // 1 if a clock answers with a valid date
int rtc_read(DateTime *t);              // 1 if the date read is valid
void rtc_set(const DateTime *t);        // reset (clears the power-lost flag), 24-hour mode, date and time
int rtc_days_in_month(int year, int month);
