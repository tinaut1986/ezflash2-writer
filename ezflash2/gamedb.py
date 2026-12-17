"""Game information from libretro: the No-Intro list of GBA ROMs (full name, region, languages, game code, size,
CRC32 and SHA-1), the extra metadata keyed by CRC (genre, developer, publisher, year, players) and the box art,
title screen and in-game picture from libretro-thumbnails.

Everything is public on GitHub and needs no key. The lists are downloaded once and refreshed every 30 days;
pictures are downloaded when first shown. All of it is kept in the app's data folder (paths.data_dir()/gamedb).
Only used when the user turns it on (Ajustes > General): the requests reveal which games are looked up.

A ROM in an EZ-Flash II is found by its game code (header 0xAC), which survives the save patch and the
EZLoader's header changes; an original cart's dump also by its SHA-1 / CRC, which tells a good dump."""
import hashlib
import re
import time
import unicodedata
import urllib.parse
import zlib

from .paths import data_dir

SYSTEM = 'Nintendo - Game Boy Advance'
DB = 'https://raw.githubusercontent.com/libretro/libretro-database/master/metadat'
THUMBS = 'https://raw.githubusercontent.com/libretro-thumbnails/Nintendo_-_Game_Boy_Advance/master'
EXTRAS = {'genre': 'genre', 'developer': 'developer', 'publisher': 'publisher', 'releaseyear': 'releaseyear',
          'maxusers': 'users'}
KINDS = ('Named_Boxarts', 'Named_Titles', 'Named_Snaps')
MAX_AGE = 30 * 24 * 3600
# entries that are not the plain retail game, picked only when nothing else has the code
SECONDARY = re.compile(r'\((?:Virtual Console|Beta[^)]*|Proto[^)]*|Demo|Sample|Kiosk|Debug|Promo|Rev [^)]*)\)')


def cache_dir():
    d = data_dir() / 'gamedb'
    d.mkdir(parents=True, exist_ok=True)
    return d


def _get(url, timeout=30):
    from .updater import _get as get           # same TLS context and User-Agent as the updater
    return get(url, timeout=timeout)


def _fetch_dat(folder, refresh=False):
    """A DAT file, from the cache when fresh enough."""
    path = cache_dir() / f'{folder}.dat'
    if not refresh and path.is_file() and time.time() - path.stat().st_mtime < MAX_AGE:
        return path.read_text(encoding='utf-8')
    try:
        text = _get(f'{DB}/{folder}/{urllib.parse.quote(SYSTEM)}.dat').decode('utf-8')
    except OSError:
        if path.is_file():                      # offline: an old list is better than none
            return path.read_text(encoding='utf-8')
        raise
    path.write_text(text, encoding='utf-8')
    return text


_known = (None, None)       # (mtime of the cached list, its codes)


def known_codes():
    """The game codes in the cached No-Intro list, or None when there is no cached list (the game info is
    off, or was never loaded). Only reads the cache: never goes to the network, whatever the settings,
    so recognising an original cart reveals nothing."""
    global _known
    path = data_dir() / 'gamedb' / 'no-intro.dat'
    try:
        mtime = path.stat().st_mtime
        if _known[0] != mtime:
            codes = set(re.findall(r'serial "([A-Z0-9]{4})"', path.read_text(encoding='utf-8')))
            _known = (mtime, codes or None)
    except OSError:
        return None
    return _known[1]


_GAME = re.compile(r'^game \($(.*?)^\)$', re.S | re.M)
_FIELD = re.compile(r'^\t(\w+) "?([^"\n]*?)"?$', re.M)
_ROM = re.compile(r'rom \((.*?)\)\s*$', re.M)


def _rom_fields(text):
    out = {}
    for m in re.finditer(r'(\w+) ("[^"]*"|\S+)', text):
        out[m.group(1)] = m.group(2).strip('"')
    return out


def parse_nointro(text):
    games = []
    for block in _GAME.finditer(text):
        body = block.group(1)
        fields = dict((k, v) for k, v in _FIELD.findall(body) if k != 'rom')
        rom = _ROM.search(body)
        r = _rom_fields(rom.group(1)) if rom else {}
        games.append({
            'name': fields.get('name', ''), 'region': fields.get('region', ''),
            'language': fields.get('language', ''), 'serial': r.get('serial') or fields.get('serial', ''),
            'file': r.get('name', ''), 'size': int(r.get('size', 0) or 0),
            'crc': r.get('crc', '').upper(), 'sha1': r.get('sha1', '').upper(),
        })
    return games


def parse_extra(text, field):
    """{CRC: value} from one of the metadata DATs (game ( comment ... <field> ... rom ( crc X ) ))."""
    out = {}
    for block in _GAME.finditer(text):
        body = block.group(1)
        m = re.search(rf'^\t{field} "?([^"\n]*?)"?$', body, re.M)
        c = re.search(r'crc ([0-9A-Fa-f]{8})', body)
        if m and c:
            out[c.group(1).upper()] = m.group(1)
    return out


class GameDB:
    def __init__(self, games, extras):
        self.games = games
        self.extras = extras
        self.by_serial, self.by_crc, self.by_sha1 = {}, {}, {}
        for g in games:
            if g['serial']:
                self.by_serial.setdefault(g['serial'].upper(), []).append(g)
            if g['crc']:
                self.by_crc[g['crc']] = g
            if g['sha1']:
                self.by_sha1[g['sha1']] = g

    @classmethod
    def load(cls, refresh=False):
        """Download (or read from the cache) and parse. Raises OSError if there is no network and no cache."""
        games = parse_nointro(_fetch_dat('no-intro', refresh))
        extras = {}
        for folder, field in EXTRAS.items():
            try:
                extras[folder] = parse_extra(_fetch_dat(folder, refresh), field)
            except OSError:
                extras[folder] = {}
        return cls(games, extras)

    def by_code(self, code, size=None):
        """The retail entry for a game code (the plain one before Virtual Console, betas...; the one of the
        same ROM size first when known)."""
        cands = self.by_serial.get((code or '').upper(), [])
        if not cands:
            return None
        cands = sorted(cands, key=lambda g: (bool(SECONDARY.search(g['name'])), size is not None and g['size'] != size))
        return cands[0]

    def by_rom(self, rom):
        """The entry whose SHA-1 is this exact ROM, or None."""
        return self.by_sha1.get(hashlib.sha1(rom).hexdigest().upper())

    def details(self, g):
        crc = g['crc']
        return {k: self.extras.get(k, {}).get(crc, '') for k in EXTRAS}


def rom_hashes(rom):
    return f'{zlib.crc32(rom) & 0xFFFFFFFF:08X}', hashlib.sha1(rom).hexdigest().upper()


def thumb_file_name(name):
    """libretro-thumbnails replaces these characters with '_' in file names."""
    return re.sub(r'[&*/:`<>?\\|"]', '_', name) + '.png'


def thumbnail(name, kind):
    """Path of a cached picture (downloaded now if needed), or None if libretro has none."""
    path = cache_dir() / kind / thumb_file_name(name)
    miss = path.with_suffix('.missing')
    if path.is_file():
        return path
    if miss.is_file() and time.time() - miss.stat().st_mtime < MAX_AGE:
        return None
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        data = _get(f'{THUMBS}/{kind}/{urllib.parse.quote(thumb_file_name(name))}')
    except OSError as e:
        if getattr(e, 'code', None) == 404:
            miss.write_bytes(b'')
            return None
        raise
    path.write_bytes(data)
    return path


def short_name(name, limit=30):
    """A menu name from a No-Intro name: without the (...) groups, plain ASCII, at most `limit` characters."""
    base = re.sub(r'\s*\([^)]*\)', '', name).strip()
    base = unicodedata.normalize('NFKD', base).encode('ascii', 'ignore').decode('ascii')
    base = re.sub(r'\s+', ' ', base)
    if len(base) > limit and ' - ' in base:
        base = base.split(' - ')[0]             # the main title when title + subtitle do not fit
    return base[:limit].rstrip()


def region_flag(region):
    """Short form of a No-Intro region for the table."""
    short = {'USA': 'US', 'Europe': 'EU', 'Japan': 'JP', 'Spain': 'ES', 'France': 'FR', 'Germany': 'DE',
             'Italy': 'IT', 'Netherlands': 'NL', 'Sweden': 'SE', 'Korea': 'KR', 'China': 'CN', 'Australia': 'AU',
             'World': 'World'}
    return ', '.join(short.get(r.strip(), r.strip()) for r in region.split('/') if r.strip())
