"""Ask the emulated EZClient which flash ID it reads from each simulated family."""
import sys
sys.path.insert(0, '.')
import ezsim
from ezemu import EZEmu

EXE = sys.argv[1]
for fam in sys.argv[2:] or list(ezsim.FAMILIES):
    lines = []
    cart = ezsim.Cart(ezsim.FAMILIES[fam], b'\x12\x34' * 0x100000)
    cart.flashcmd = True                        # EZClient turns flash commands on (+0x3C) before this
    w = ezsim.Writer(cart, lines.append)
    emu = EZEmu(EXE, w, lines.append)
    dev = emu.alloc(0x3460)
    emu.w32(dev, 0x45C78C)                      # base device vtable
    ov = emu.alloc(0x20)
    emu.w32(ov + 0x10, 0x5678)
    emu.w32(dev + 0x3438, ov)                   # OVERLAPPED of the base constructor
    emu.w32(dev + 0x343C, 0x5678)
    hptr = emu.alloc(4)
    ok = emu.call(0x422830, this=dev, args=[hptr]) & 0xFF   # open \\.\Ezw-0
    h = emu.u32(hptr)
    emu.call(0x4225B0, this=dev, args=[hptr])                  # session open
    ident = emu.call(0x423830, this=dev, args=[hptr])
    print(f'{fam:10s} open={ok} id={ident:08X} bus ops={sum(1 for l in lines if l.startswith(("  W", "  R")))} {emu.failed or ""}')
