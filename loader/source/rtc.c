// S-3511 real-time clock on the cart GPIO port (GBATEK "GBA Cart Real-Time Clock").
//   0x080000C4 data: bit0 SCK, bit1 SIO, bit2 CS     0x080000C6 direction (1 = out)     0x080000C8 1 = readable
// A transfer: CS high, a command byte 0110 ccc r sent most significant bit first, then data bytes least
// significant bit first; a bit is set with SCK low and taken on the rising edge. Date and time are BCD.
#include "rtc.h"

#define GPIO_DATA (*(vu16 *)0x080000C4)
#define GPIO_DIR  (*(vu16 *)0x080000C6)
#define GPIO_CTRL (*(vu16 *)0x080000C8)

#define CMD_RESET          0x60
#define CMD_WRITE_STATUS   0x62
#define CMD_READ_DATETIME  0x65
#define CMD_WRITE_DATETIME 0x64
#define STATUS_24H         0x40

static void begin(void) {
    GPIO_CTRL = 1;
    GPIO_DIR = 7;
    GPIO_DATA = 1;          // CS low, SCK high
    GPIO_DATA = 5;          // CS high: a transfer starts
}

static void end(void) {
    GPIO_DATA = 1;
    GPIO_DIR = 0;
    GPIO_CTRL = 0;
}

static void send(u8 v, int msb_first) {
    for (int i = 0; i < 8; i++) {
        int bit = ((msb_first ? v >> (7 - i) : v >> i) & 1) << 1;
        GPIO_DATA = 4 | bit;
        GPIO_DATA = 5 | bit;
    }
}

static u8 recv(void) {
    u8 v = 0;
    for (int i = 0; i < 8; i++) {
        GPIO_DATA = 4;
        GPIO_DATA = 5;
        v |= ((GPIO_DATA >> 1) & 1) << i;
    }
    return v;
}

static void command(u8 cmd, const u8 *out, int n_out, u8 *in, int n_in) {
    begin();
    send(cmd, 1);
    for (int i = 0; i < n_out; i++) send(out[i], 0);
    if (n_in) {
        GPIO_DIR = 5;       // SIO becomes an input
        for (int i = 0; i < n_in; i++) in[i] = recv();
    }
    end();
}

static int unbcd(u8 b, int *v) {
    if ((b >> 4) > 9 || (b & 15) > 9) return 0;
    *v = (b >> 4) * 10 + (b & 15);
    return 1;
}

static u8 bcd(int v) { return (u8)((v / 10) << 4 | v % 10); }

int rtc_days_in_month(int year, int month) {
    static const u8 days[12] = {31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31};
    if (month == 2 && year % 4 == 0) return 29;        // 2000-2099: every fourth year
    return days[month - 1];
}

int rtc_read(DateTime *t) {
    u8 r[7];
    command(CMD_READ_DATETIME, 0, 0, r, 7);
    int y, mo, d, h, mi, s;
    if (!unbcd(r[0], &y) || !unbcd(r[1] & 0x1F, &mo) || !unbcd(r[2] & 0x3F, &d) || !unbcd(r[4] & 0x3F, &h)
        || !unbcd(r[5] & 0x7F, &mi) || !unbcd(r[6] & 0x7F, &s))
        return 0;
    if (mo < 1 || mo > 12 || d < 1 || d > 31 || h > 23 || mi > 59 || s > 59) return 0;
    t->year = 2000 + y; t->month = mo; t->day = d; t->hour = h; t->minute = mi; t->second = s;
    return 1;
}

int rtc_present(void) {
    DateTime t;
    return rtc_read(&t);
}

static int weekday(int y, int m, int d) {        // 0 = Sunday (Sakamoto)
    static const u8 off[12] = {0, 3, 2, 5, 0, 3, 5, 1, 4, 6, 2, 4};
    if (m < 3) y--;
    return (y + y / 4 - y / 100 + y / 400 + off[m - 1] + d) % 7;
}

void rtc_set(const DateTime *t) {
    u8 st = STATUS_24H;
    u8 d[7] = {bcd(t->year - 2000), bcd(t->month), bcd(t->day), bcd(weekday(t->year, t->month, t->day)),
               bcd(t->hour), bcd(t->minute), bcd(t->second)};
    command(CMD_RESET, 0, 0, 0, 0);
    command(CMD_WRITE_STATUS, &st, 1, 0, 0);
    command(CMD_WRITE_DATETIME, d, 7, 0, 0);
}
