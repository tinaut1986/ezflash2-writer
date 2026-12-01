// Minimal test ROM for EZ-Flash II Writer: draws coloured bars in mode 3. No saves.
#include <gba_video.h>
#include <gba_systemcalls.h>
#include <gba_interrupt.h>

int main(void) {
    irqInit();
    irqEnable(IRQ_VBLANK);
    SetMode(MODE_3 | BG2_ON);
    static const u16 colours[] = { RGB5(31, 0, 0), RGB5(31, 31, 0), RGB5(0, 31, 0),
                                   RGB5(0, 31, 31), RGB5(0, 0, 31), RGB5(31, 0, 31) };
    for (int y = 0; y < 160; y++)
        for (int x = 0; x < 240; x++)
            ((u16 *)VRAM)[y * 240 + x] = colours[x / 40];
    for (;;) VBlankIntrWait();
}
