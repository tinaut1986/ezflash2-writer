"""Check the open firmware against the original on the same cart (issue #1). Read-only: no erase, no
program, no SRAM writes (only the EZ-Flash registers that every read already uses).

    python tools/fw_check.py --fw original     # writer freshly plugged in: loads the original
    (unplug, plug in again)
    python tools/fw_check.py --fw open         # loads the open firmware, compares with the first run

Each run saves dumps/fw_check_<firmware>.json. With both files present the results are compared.
"""
import argparse
import hashlib
import json
import pathlib
import random
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from ezflash2 import firmware, usbdev  # noqa: E402
from ezflash2.cart import EZCart, WINDOW  # noqa: E402

KIB = 1024


def h(b):
    return hashlib.sha256(b).hexdigest()[:16]


def legacy_read(w, off, n):
    """Command 0x01 one 128 KiB window at a time, as the app does with the original firmware."""
    out = bytearray()
    while n:
        chunk = min(n, WINDOW - off % WINDOW)
        out += w.read(off, chunk)
        off += chunk
        n -= chunk
    return bytes(out)


def timed(fn, *a):
    t = time.time()
    r = fn(*a)
    return r, time.time() - t


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--fw', choices=firmware.KINDS, required=True, help='firmware to load if the writer is cold')
    ap.add_argument('--size', type=int, default=1024, help='KiB read for the speed/compare test (default 1024)')
    args = ap.parse_args()

    recs = firmware.load(args.fw)
    if recs is None:
        sys.exit(f'no {args.fw} firmware available')
    print('writer:', usbdev.ensure_warm(recs))
    w = usbdev.Writer()
    kind = 'open' if w.open_fw else 'original'
    print(f'running firmware: {w.product!r} ({kind})')
    if kind != args.fw:
        print(f'note: the writer was already running the {kind} firmware; unplug it to load {args.fw}')
    res = {'firmware': kind, 'product': w.product}

    c = EZCart(w)
    res['present'] = c.open()
    print('cart present:', res['present'])
    try:
        # single halfword reads (0x1A)
        hws = [0, 1, 0x2, 0x58, 0x5E, 0xFFFF, 0x10000, 0x10001, 0x7FFFF, 0xC60000]
        res['r16'] = {f'{a:#x}': c._run([[0x1A, a & 0xFF, (a >> 8) & 0xFF, a >> 16]])[0].hex() for a in hws}
        print('0x1A reads:', res['r16'])

        # sequential reads (0x01), speed
        n = args.size * KIB
        data, dt = timed(legacy_read, w, 0, n)
        res['legacy_read'] = h(data)
        res['legacy_kib_s'] = round(n / KIB / dt, 1)
        print(f'0x01 read {args.size} KiB: {res["legacy_kib_s"]} KiB/s, sha {res["legacy_read"]}')
        again = legacy_read(w, 0, n)
        res['legacy_repeatable'] = again == data
        print('  second pass identical:', res['legacy_repeatable'])

        # scattered short reads (catch address/stream problems a long read can hide)
        rnd = random.Random(1)
        offs = [rnd.randrange(0, 32 * 1024 * KIB // 64) * 64 for _ in range(128)]
        res['scattered'] = h(b''.join(w.read(o, 64) for o in offs))
        print('128 scattered 64-byte reads, sha', res['scattered'])

        # SRAM window 0 via 0x03 (registers only)
        c._reg(0xE0, 0)
        w.cmd([0x03, 0x00, 0x00])
        sram = bytes(w.dev.read(0x82, 0x10000, timeout=20000))
        res['sram0'] = h(sram)
        print('SRAM first 64 KiB (0x03), sha', res['sram0'])

        if w.open_fw:
            res['status'] = w.status()
            print('status (0x30):', res['status'])
            cdata, dt = timed(w.read_counted, 0, n)
            res['counted_same'] = cdata == data
            res['counted_kib_s'] = round(n / KIB / dt, 1)
            print(f'0x31 read {args.size} KiB: {res["counted_kib_s"]} KiB/s, same as 0x01: {res["counted_same"]}')
            ok = True
            for off in (WINDOW - 64, WINDOW - 32, 3 * WINDOW - 96, 0x7FFFC0):
                ok &= w.read_counted(off, 128) == legacy_read(w, off, 128)
            res['boundaries_ok'] = ok
            print('reads across 128 KiB boundaries match 0x01 per window:', ok)
            c._reg(0xE0, 0)
            res['sram_counted_same'] = w.read_sram_counted(0, 0x10000) == sram
            print('SRAM via 0x33 same as 0x03:', res['sram_counted_same'])
            res['status_after'] = w.status()
            print('status after:', res['status_after'])
    finally:
        c._reg(0xE0, 0)
        c.close()

    out = ROOT / 'dumps'
    out.mkdir(exist_ok=True)
    (out / f'fw_check_{kind}.json').write_text(json.dumps(res, indent=2))
    other = out / f'fw_check_{"original" if kind == "open" else "open"}.json'
    if other.is_file():
        o = json.loads(other.read_text())
        print(f'\ncompared with {other.name}:')
        bad = False
        for k in ('present', 'r16', 'legacy_read', 'scattered', 'sram0'):
            same = o.get(k) == res.get(k)
            bad |= not same
            print(f'  {k:12} {"same" if same else "DIFFERENT"}')
        for k in ('legacy_repeatable', 'counted_same', 'boundaries_ok', 'sram_counted_same'):
            for r in (res, o):
                if k in r and not r[k]:
                    bad = True
                    print(f'  {k} failed with the {r["firmware"]} firmware')
        print('RESULT:', 'everything matches' if not bad else 'differences found (see above)')


if __name__ == '__main__':
    main()
