"""Find Cypress EZ-USB loader firmware (INTEL_HEX_RECORD arrays) inside a driver .sys.

Record layout from the Cypress EZ-USB loader sample (MSVC, natural alignment):
  BYTE Length; (pad); WORD Address; BYTE Type; BYTE Data[16]; (pad)  -> 22 bytes
The array ends with a record of Type 1 (EOF).
"""
import struct, sys

REC = 22

def scan(buf):
    found = []
    i = 0
    while i + REC <= len(buf):
        recs = []
        j = i
        while j + REC <= len(buf):
            ln = buf[j]; addr = struct.unpack_from('<H', buf, j + 2)[0]; typ = buf[j + 4]
            if typ == 0 and 1 <= ln <= 16:
                recs.append((addr, bytes(buf[j + 5:j + 5 + ln])))
                j += REC
                continue
            if typ == 1 and ln == 0 and len(recs) >= 4:
                found.append((i, j + REC, recs))
            break
        if found and found[-1][0] == i:
            i = found[-1][1]
        else:
            i += 1
    return found

def to_ihex(recs):
    out = []
    for addr, data in recs:
        rec = bytes([len(data), addr >> 8, addr & 0xFF, 0]) + data
        out.append(':' + rec.hex().upper() + '%02X' % ((-sum(rec)) & 0xFF))
    out.append(':00000001FF')
    return '\n'.join(out) + '\n'

if __name__ == '__main__':
    src, prefix = sys.argv[1], sys.argv[2]
    buf = open(src, 'rb').read()
    for n, (start, end, recs) in enumerate(scan(buf)):
        lo = min(a for a, _ in recs); hi = max(a + len(d) for a, d in recs)
        total = sum(len(d) for _, d in recs)
        name = f'{prefix}_{n}.hex'
        open(name, 'w').write(to_ihex(recs))
        print(f'{name}: file 0x{start:X}-0x{end:X}, {len(recs)} records, {total} bytes, addr 0x{lo:04X}-0x{hi:04X}')
