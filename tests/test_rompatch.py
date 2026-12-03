"""Offline test of ezflash2/rompatch.py (IPS, UPS, BPS). Run: python -m pytest tests/test_rompatch.py"""
import os
import pathlib
import sys
import zlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from ezflash2 import rompatch  # noqa: E402


def varint(n):
    out = bytearray()
    while True:
        x = n & 0x7F
        n >>= 7
        if n == 0:
            out.append(0x80 | x)
            return bytes(out)
        out.append(x)
        n -= 1


def crc(b):
    return (zlib.crc32(b) & 0xFFFFFFFF).to_bytes(4, 'little')


def footer(body, src, dst):
    body = body + crc(src) + crc(dst)
    return body + crc(body)


def test_rompatch():
    src = bytes(os.urandom(4096))
    dst = bytearray(src)
    dst[100:104] = b'ABCD'
    dst[2000:2600] = b'\x55' * 600
    dst += b'tail!'
    dst = bytes(dst)

    # IPS: one record, one run, and growing the file
    ips = (b'PATCH' + (100).to_bytes(3, 'big') + (4).to_bytes(2, 'big') + b'ABCD'
           + (2000).to_bytes(3, 'big') + b'\0\0' + (600).to_bytes(2, 'big') + b'\x55'
           + (4096).to_bytes(3, 'big') + (5).to_bytes(2, 'big') + b'tail!' + b'EOF')
    assert rompatch.apply(src, ips) == dst

    # UPS: XOR hunks
    body = bytearray(b'UPS1' + varint(len(src)) + varint(len(dst)))
    at = 0
    i = 0
    while i < len(dst):
        a = src[i] if i < len(src) else 0
        if a == dst[i]:
            i += 1
            continue
        body += varint(i - at)
        while i < len(dst) and (src[i] if i < len(src) else 0) != dst[i]:
            body.append((src[i] if i < len(src) else 0) ^ dst[i])
            i += 1
        body.append(0)
        at = i + 1
        i += 1
    ups = footer(bytes(body), src, dst)
    assert rompatch.apply(src, ups) == dst

    # BPS: SourceRead, TargetRead, SourceCopy (backwards) and an overlapping TargetCopy
    target = src[:100] + b'XY' + src[10:20] + b'Z' * 1 + b'ZZZZZZ'
    body = bytearray(b'BPS1' + varint(len(src)) + varint(len(target)) + varint(0))
    body += varint(((100 - 1) << 2) | 0)                   # SourceRead 100
    body += varint(((2 - 1) << 2) | 1) + b'XY'            # TargetRead 2
    body += varint(((10 - 1) << 2) | 2) + varint((10 << 1) | 0)   # SourceCopy 10 from 10
    body += varint(((1 - 1) << 2) | 1) + b'Z'             # TargetRead 1
    body += varint(((6 - 1) << 2) | 3) + varint((112 << 1) | 0)   # TargetCopy 6 from 112 (the Z, overlapping)
    bps = footer(bytes(body), src, target)
    assert rompatch.apply(src, bps) == target, rompatch.apply(src, bps)[-12:]

    # the wrong ROM, a damaged patch, something that is not a patch
    for bad_rom, patch in ((src[:-1] + b'?', ups), (src[:-1] + b'?', bps)):
        try:
            rompatch.apply(bad_rom, patch)
            raise AssertionError('accepted a patch for another ROM')
        except rompatch.PatchError:
            pass
    try:
        rompatch.apply(src, ups[:-1] + bytes([ups[-1] ^ 1]))
        raise AssertionError('accepted a damaged patch')
    except rompatch.PatchError:
        pass
    try:
        rompatch.apply(src, b'not a patch')
        raise AssertionError('accepted garbage')
    except rompatch.PatchError:
        pass
    assert rompatch.kind(ips) == 'IPS' and rompatch.kind(ups) == 'UPS' and rompatch.kind(bps) == 'BPS'
