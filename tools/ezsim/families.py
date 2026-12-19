"""Every flash family EZClient knows, as simulated carts, with the EZClient class that handles it.

The chip models are only as detailed as EZClient's flows need (ID answers, status 0x80, programming
so the result can be checked where the layout is known). What matters for our implementation is the
traffic EZClient and the original firmware produce for each family (record.py), not the chips."""
import ezsim

EON_ID = {0: 0x1C, 0x1000: 0x1C, 0x802000: 0x1C, 0x803000: 0x1C}


def fam(cmd, chips=2, page=0, idmap=None, unlock=(0x555, 0x2AA), **kw):
    f = {'cmd': cmd, 'chips': chips, 'unlock': unlock, 'block_words': 0x10000, 'id': {}}
    if page:
        f['page_words'] = page
    if idmap is not None:
        f['idmap'] = idmap
    f.update(kw)
    return f


# name: (expected EZClient ID or None, vtable, constructor, family, models from EZClient's strings)
FAMILIES = {
    'amd': (0x00001212, 0x45C814, 0x424810, ezsim.FAMILIES['amd'], 'EZ2 256M/512M (two AMD-type chips)'),
    'intel128': (0x18188989, 0x45C884, 0x424C60, ezsim.FAMILIES['intel128'], 'Intel StrataFlash 28F128J3'),
    'intel64': (0x17178989, 0x45C884, 0x424C60, ezsim.FAMILIES['intel64'], 'Intel StrataFlash 28F640J3'),
    'sharp': (0x88018801, 0x45C8F4, 0x425100,
              fam('intel', 4, idmap={4: 0x8801, 5: 0x8801, 6: 0x8801, 7: 0x8801}), '4 chips, word program'),
    'st20': (0x201C1C20, 0x45C6AC, 0x421300,
             fam('intel', 4, 128, idmap={4: 0x20, 5: 0x20, 6: 0x20, 7: 0x20}), '4 chips, 1 KiB pages'),
    'st2a': (0x2A1C2A1C, 0x45C6AC, 0x421300,
             fam('intel', 4, 128, idmap={4: 0x2A, 5: 0x2A, 6: 0x2A, 7: 0x2A}), 'EZ1 256M'),
    'eon2b': (0x1C2B1C2B, 0x45C9D4, 0x4266A0,
              fam('intel', 4, 128, idmap={**EON_ID, 1: 0x2B, 0x1001: 0x2B, 0x802001: 0x2B, 0x803001: 0x2B}), 'EON'),
    'eon20': (0x1C201C20, 0x45CA44, 0x427100,
              fam('intel', 4, 128, idmap={**EON_ID, 1: 0x20, 0x1001: 0x20, 0x802001: 0x20, 0x803001: 0x20}),
              'EON (EZ2 256M)'),
    'eon21': (0x1C211C21, 0x45C964, 0x425BB0,
              fam('intel', 4, 128, idmap={**EON_ID, 1: 0x21, 0x1001: 0x21, 0x802001: 0x21, 0x803001: 0x21}),
              'EON EZ2 256/EZ2 128/EZ1 128 (board register)'),
    'ez128m2m': (0x22B92200, 0x45CAB4, 0x4277F0, fam('amd', 1, idmap={0xF: 0x2200, 0x800001: 0x22B9}), 'EZ2 128M+2M (one AMD-type chip)'),
    'ezlink': (0x01880188, 0x45C71C, 0x4219D0, fam('intel', 4), 'EZLink 256M'),
}
