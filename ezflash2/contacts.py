"""Quick contact test: read the first item's header several times and compare it with the Nintendo
logo every GBA ROM carries, to tell which data lines (and cart edge pins) are not making contact.

The 16 data lines are multiplexed with address lines A0-A15, so a bad pin also corrupts addresses.
Read-only.
"""
from .cart import EZCart
from .i18n import tr

# Nintendo logo, GBA header 0x04-0x9F (156 bytes); same in every cart
LOGO = bytes.fromhex(
    '24ffae51699aa2213d84820a84e409ad11248b98c0817f21a352be199309ce2010464a4af82731ec58c7e833'
    '82e3cebf85f4df94ce4b09c194568ac01372a7fc9f844d73a3ca9a615897a327fc039876231dc761030'
    '4ae56bf38840040a70efdff52fe036f9530f197fbc08560d68025a963be03014e38e2f9a234ffbb3e03'
    '44780090cb88113a9465c07c6387f03cafd625e48b380aac7221d4f807')

PIN = {bit: 6 + bit for bit in range(16)}  # GBA cart edge: AD0..AD15 are pins 6..21


def line_errors(reads):
    """Per data line (D0..D15): how many logo halfwords had that bit wrong, over all reads."""
    errs = [0] * 16
    for r in reads:
        got = r[4:4 + len(LOGO)].ljust(len(LOGO), b'\0')    # a short read counts as wrong bits
        for i in range(0, len(LOGO), 2):
            x = (got[i] | got[i + 1] << 8) ^ (LOGO[i] | LOGO[i + 1] << 8)
            for b in range(16):
                if x >> b & 1:
                    errs[b] += 1
    return errs


def test(reads=8, cart=None):
    """Return a dict: ok, present, stable, bad_lines [(line, pin, error_rate)], samples."""
    own = cart is None
    c = cart or EZCart()
    if own:
        c.present = c.open()
    try:
        data = [c.w.read(0, 256) for _ in range(reads)]
        # high address lines A16-A23 (pins 22-29, byte address bits 17-24): if reading at 1<<k gives the
        # same bytes as at 0, line k is stuck (the header at 0 does not repeat elsewhere on a real cart)
        base = data[0][:64]
        limit = 1 << 25
        if getattr(c, 'original', None):        # past its end an original cart may repeat its ROM
            from .original import rom_size
            limit = rom_size(c.w)
        bad_addr = [(k - 1, k + 5) for k in range(17, 25) if 1 << k < limit and c.w.read(1 << k, 64) == base]
    finally:
        if own:
            c.close()
    errs = line_errors(data)
    per = len(LOGO) // 2 * reads
    bad = [(b, PIN[b], errs[b] / per) for b in range(16) if errs[b]]
    stable = all(d == data[0] for d in data)
    known = c.present or bool(getattr(c, 'original', None))     # an EZ-Flash, or an original cart by its header
    return {'ok': known and stable and not bad and not bad_addr, 'present': known, 'stable': stable,
            'bad_lines': bad, 'bad_addr': bad_addr,
            'title': data[0][0xA0:0xAC].split(b'\0')[0].decode('ascii', 'replace'),
            'diag': list(getattr(c, 'diag', []))}


def describe(res):
    if res['ok']:
        return tr('Contactos bien: la cabecera se lee perfecta y estable.')
    if res.get('bad_addr'):
        lines = ', '.join(f'A{a} (pin {p})' for a, p in res['bad_addr'])
        return tr('Falso contacto en una línea de dirección: {lines}. Todo se lee desde otra posición. Recoloca la '
                  'tarjeta o limpia esos pines (el pin 1 es el del extremo con la muesca).', lines=lines)
    if len(res['bad_lines']) >= 12 and min(r for _, _, r in res['bad_lines']) > 0.3:
        return tr('No llega nada coherente de la tarjeta (todas las líneas fallan al azar): falla la alimentación o '
                  'el control (pines 1-5 o 30-32), o la tarjeta no está bien metida. Recolócala hasta el fondo.')
    if res['bad_lines']:
        lines = ', '.join(f'D{b} (pin {p}, {rate:.0%})' for b, p, rate in res['bad_lines'])
        return tr('Falso contacto en: {lines}. Recoloca la tarjeta o limpia esos pines (el pin 1 es el del extremo '
                  'con la muesca de alimentación).', lines=lines)
    if not res['present']:
        return tr('La tarjeta no responde a la detección aunque la cabecera parezca bien: recolócala.')
    return tr('La cabecera cambia entre lecturas: recoloca la tarjeta.')
