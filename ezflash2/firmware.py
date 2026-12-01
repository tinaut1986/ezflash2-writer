"""EZ-Writer 8051 firmware: the project's own (firmware/ezwriter.c) or the original one, and upload.

The open firmware ships with the app (ezwriter_open.hex, built from firmware/). The original is not
shipped: it is pulled out of the user's own copy of the EZClient package (the .zip, the USB_Drivers
folder, or ezwinit.sys itself).
"""
import os
import pathlib
import struct
import time
import zipfile

from .i18n import tr

COLD = (0x0547, 0x2131)
WARM = (0x0548, 0x1005)
CPUCS = 0x7F92
REC = 22  # sizeof(INTEL_HEX_RECORD) in the Cypress loader sample (MSVC alignment)


def _scan_records(buf):
    """Yield INTEL_HEX_RECORD arrays: lists of (addr, data), terminated by a Type 1 record."""
    i = 0
    while i + REC <= len(buf):
        recs, j = [], i
        while j + REC <= len(buf):
            ln, typ = buf[j], buf[j + 4]
            addr = struct.unpack_from('<H', buf, j + 2)[0]
            if typ == 0 and 1 <= ln <= 16:
                recs.append((addr, bytes(buf[j + 5:j + 5 + ln])))
                j += REC
                continue
            if typ == 1 and ln == 0 and len(recs) >= 4:
                yield recs
                i = j + REC
                break
            break
        else:
            break
        if not (typ == 1 and ln == 0 and len(recs) >= 4):
            i += 1


def _descriptor_ids(recs):
    mem = bytearray(0x2000)
    for a, d in recs:
        if a + len(d) <= len(mem):
            mem[a:a + len(d)] = d
    k = mem.find(bytes([0x12, 0x01, 0x00, 0x01]))
    if k < 0:
        return None
    return struct.unpack_from('<HH', mem, k + 8)


def extract_from_sys(data):
    """Return the EZ-Writer firmware records from ezwinit.sys bytes (the image that enumerates as 0548:1005)."""
    for recs in _scan_records(data):
        if _descriptor_ids(recs) == WARM:
            return recs
    raise ValueError(tr('No hay firmware del EZ-Writer (0548:1005) en este archivo.'))


def extract(path):
    """Accept the EZClient .zip, a folder that contains ezwinit.sys, or ezwinit.sys itself."""
    p = pathlib.Path(path)
    if p.is_dir():
        hits = list(p.rglob('ezwinit.sys'))
        if not hits:
            raise ValueError(tr('No hay ningún ezwinit.sys dentro de {path}.', path=p))
        return extract_from_sys(hits[0].read_bytes())
    if p.suffix.lower() == '.zip':
        with zipfile.ZipFile(p) as z:
            names = [n for n in z.namelist() if n.lower().endswith('ezwinit.sys')]
            if not names:
                raise ValueError(tr('El ZIP no contiene ezwinit.sys.'))
            return extract_from_sys(z.read(names[0]))
    return extract_from_sys(p.read_bytes())


def to_ihex(recs):
    lines = []
    for addr, data in recs:
        rec = bytes([len(data), addr >> 8, addr & 0xFF, 0]) + data
        lines.append(':' + rec.hex().upper() + '%02X' % ((-sum(rec)) & 0xFF))
    lines.append(':00000001FF')
    return '\n'.join(lines) + '\n'


def from_ihex(text):
    recs = []
    for line in text.splitlines():
        line = line.strip()
        if not line.startswith(':'):
            continue
        b = bytes.fromhex(line[1:])
        if b[3] == 0:
            recs.append(((b[1] << 8) | b[2], b[4:4 + b[0]]))
    return recs


# --- where the extracted firmware is kept ----------------------------------------------------

def store_dir():
    base = os.environ.get('LOCALAPPDATA') or str(pathlib.Path.home())
    return pathlib.Path(base) / 'EZFlash2Writer'


def stored_path():
    return store_dir() / 'ezwriter_fw.hex'


def load_stored():
    """Return the stored firmware records, or None. Also accepts a repo checkout's fw/ezwinit_0.hex."""
    for p in (stored_path(), pathlib.Path(__file__).resolve().parent.parent / 'fw' / 'ezwinit_0.hex'):
        if p.is_file():
            return from_ihex(p.read_text())
    return None


def save(recs):
    store_dir().mkdir(parents=True, exist_ok=True)
    stored_path().write_text(to_ihex(recs))


OPEN_HEX = pathlib.Path(__file__).resolve().parent / 'ezwriter_open.hex'
KINDS = ('open', 'original')


def load_open():
    return from_ihex(OPEN_HEX.read_text()) if OPEN_HEX.is_file() else None


def load(kind):
    """Records for the firmware the user chose ('open' or 'original'), or None if it is missing."""
    return load_open() if kind == 'open' else load_stored()


# --- upload ----------------------------------------------------------------------------------

def upload(dev, recs):
    """Upload to a cold AN2131 with vendor request 0xA0, verify, then start the 8051."""
    import usb.core
    import usb.util
    poke = lambda addr, data: dev.ctrl_transfer(0x40, 0xA0, addr, 0, data, timeout=1000)  # noqa: E731
    poke(CPUCS, b'\x01')
    for addr, data in recs:
        poke(addr, data)
    for addr, data in recs:
        if bytes(dev.ctrl_transfer(0xC0, 0xA0, addr, 0, len(data), timeout=1000)) != data:
            raise IOError(f'firmware verify failed at {addr:#06x}; 8051 left in reset')
    try:
        poke(CPUCS, b'\x00')
    except usb.core.USBError:
        pass  # the chip may drop off the bus immediately
    usb.util.dispose_resources(dev)
    time.sleep(0.2)
