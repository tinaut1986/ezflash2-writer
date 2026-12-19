"""Flash chip families of the EZ-Flash carts, identified the way EZClient does it.

identify() sends exactly EZClient's probe sequence (its routine at 0x423830, docs/ezclient-models.md) and
returns the same 32-bit ID; FAMILIES maps each ID to the family that writes it. The sequence and the IDs
are checked against EZClient itself, run in an emulator against simulated carts (tests/golden,
tools/ezsim/record.py), in tests/test_chips.py.

w16(hw, value) is one bus write (command 0x19) and r16(hw) one bus read (command 0x1A), at halfword
addresses (GBA address = 0x08000000 + 2 * hw)."""

UNKNOWN = 0xFFFFFFFF

# ID -> (family, models EZClient names for it)
FAMILIES = {
    0x00001212: ('amd', 'EZ2 256M / 512M, EZ1 256M (AMD-type, two chips)'),
    0x01010C0C: ('amd', 'EZ1 128M'),
    0x18188989: ('intel', 'Intel StrataFlash 28F128J3'),
    0x17178989: ('intel', 'Intel StrataFlash 28F640J3 (EZ1 128M)'),
    0x88018801: ('sharp', 'four chips, word program'),
    0x201C1C20: ('st', 'four chips, 1 KiB pages'),
    0x2A1C2A1C: ('st', 'EZ1 256M (four chips, 1 KiB pages)'),
    0x22B92200: ('amd1', 'EZ2 128M+2M (one AMD-type chip)'),
}
for _v in (0x1C201C20, 0x1C211C20, 0x1C2A1CB8, 0x1C2B1C2B, 0x1C2B1CB8, 0x1C2B1CB9, 0x1CB91C2B, 0x1CB91CB8,
            0x1CB91CB9, 0x1CB81CB8, 0x1CB81CB9):
    FAMILIES[_v] = ('eon', 'EON')
FAMILIES[0x1C2A1C2A] = ('eon', 'EON (EZ2 256M)')
FAMILIES[0x1C211C21] = ('eon', 'EON (EZ2 256 / EZ2 128 / EZ1 128, board register)')
FAMILIES[0x1C391C39] = ('eon', 'EON (EZ2 256 / EZ2 128 / EZ1 128, board register)')

_SIMPLE = (0x18188989, 0x17178989, 0x00001212, 0x01010C0C)


def _quad(r16, w16):
    """FF to halfwords 4-7, then 90 + read at each: the four-chip probe."""
    for hw in (4, 5, 6, 7):
        w16(hw, 0xFF)
    out = []
    for hw in (4, 5, 6, 7):
        w16(hw, 0x90)
        out.append(r16(hw))
    return out


def identify(w16, r16):
    """EZClient's flash identification. Returns its 32-bit ID (UNKNOWN if nothing answered)."""
    q = _quad(r16, w16)
    if all(v == 0x8801 for v in q):
        return 0x88018801
    q = _quad(r16, w16)
    a = q[0]
    if all(v == a for v in q[1:]):
        if a in (0x20, 0x21):
            return 0x201C1C20
        if a in (0x2A, 0x2B):
            return 0x2A1C2A1C

    # EON: two chip pairs, at halfwords 0 / 0x1000 and 0x802000 / 0x803000
    for hw in (0, 0x1000, 0x2000, 0x3000):
        w16(hw, 0xFF)
    for hw in (0, 0x1000, 0x802000, 0x803000):
        w16(hw, 0x90)
    m0, m1 = r16(0) & 0xFF, r16(0x1000) & 0xFF
    r16(0x802000)
    r16(0x803000)
    if m0 == 0x1C and m1 == 0x1C:
        d0, d1 = r16(1) & 0xFF, r16(0x1001) & 0xFF
        d2, d3 = r16(0x802001) & 0xFF, r16(0x803001) & 0xFF
        v = 0x1C001C00 + (d0 << 16) + d2
        if v == 0x1C2B1C2A:
            return 0x1CB91CB8 if d1 == d3 else 0x1C001C00 + (d0 << 16) + d3
        if v == 0x1C2A1C2A:
            return 0x1C2B1C2B if d1 == d3 else 0x1C001C00 + (d0 << 16) + d3
        if d0 == d2:
            if d1 == d3:
                return v
        elif d1 == d3:
            return v
        return 0x1C001C00 + (d1 << 16) + d3

    # Intel-type without unlock cycles: manufacturer / device of both chips
    w16(0, 0xFF)
    w16(1, 0xFF)
    w16(0, 0x90)
    b0, b2 = r16(0) & 0xFF, r16(2) & 0xFF
    w16(1, 0x90)
    b1, b3 = r16(1) & 0xFF, r16(3) & 0xFF
    v = b3 << 24 | b2 << 16 | b1 << 8 | b0
    if v in _SIMPLE:
        return v

    # one AMD-type x16 chip (EZ2 128M+2M): autoselect at 0x555 in both 16 MiB halves
    w16(0x555, 0xAA)
    w16(0x2AA, 0x55)
    w16(0x555, 0x90)
    lo = r16(0xF)
    w16(0x800555, 0xAA)
    w16(0x8002AA, 0x55)
    w16(0x800555, 0x90)
    hi = r16(0x800001)
    if lo == 0x2200 and hi in (0x22B9, 0x22BA):
        return 0x22B92200

    # two AMD-type chips interleaved (EZ2): reset, then autoselect each chip
    for a, b, c in ((0xAAA, 0x554, 0xF0), (0xAAB, 0x555, 0xF0)):
        w16(a, 0xAA)
        w16(b, 0x55)
        w16(a, c)
    w16(0xAAA, 0xAA)
    w16(0x554, 0x55)
    w16(0xAAA, 0x90)
    c0, c2 = r16(0x1C) & 0xFF, r16(0x1E) & 0xFF
    w16(0xAAB, 0xAA)
    w16(0x555, 0x55)
    w16(0xAAB, 0x90)
    c1, c3 = r16(0x1D) & 0xFF, r16(0x1F) & 0xFF
    v = c3 << 24 | c2 << 16 | c1 << 8 | c0
    if v in _SIMPLE:
        return v
    for hw in (0, 1, 2, 3):
        w16(hw, 0xFF)
    for hw in (0, 1, 2, 3):
        w16(hw, 0xF0)
    return UNKNOWN


def family(ident):
    """('amd' | 'intel' | ..., description) for an ID from identify(), or (None, '') if unknown."""
    return FAMILIES.get(ident, (None, ''))
