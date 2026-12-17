"""Telling an original cart from a flash cart's loader by the header alone (original.identify), before the
EZ-Flash detection writes anything: only a header that looks like a retail game's counts."""
from types import SimpleNamespace

import pytest

from cartsim import _header, checksum, ezloader_item, rom
from ezflash2 import original


def reader(img):
    return SimpleNamespace(read=lambda off, n: bytes(img[off:off + n]))


def loader(title, code):
    img = bytearray(ezloader_item())
    _header(img, title, code)
    img[0xBD] = checksum(img)
    return bytes(img)


def test_retail_game_is_original(monkeypatch):
    monkeypatch.setattr('ezflash2.gamedb.known_codes', lambda: None)       # no cached list: format only
    info = original.identify(reader(rom('ZELDA', 'BZME', 0x4000)))
    assert info and info['code'] == 'BZME'


@pytest.mark.parametrize('title,code', [('EZLOADER', 'EZLD'), ('EZLoader', 'EZLD'), ('EZLoader', ''),
                                        ('MYLOADER', ''), ('FLASHMENU', 'ab12')])
def test_loader_is_not_original_before_detection(title, code, monkeypatch):
    monkeypatch.setattr('ezflash2.gamedb.known_codes', lambda: None)
    assert original.identify(reader(loader(title, code))) is None


def test_unknown_code_waits_for_the_detection():
    r = reader(rom('HOMEBREW', 'ZZZZ', 0x4000))
    assert original.identify(r, known_codes={'BZME'}) is None
    assert original.identify(r, known_codes={'ZZZZ'})


def test_after_detection_any_valid_header_but_a_loader():
    assert original.identify(reader(rom('HOMEBREW', '', 0x4000)), strict=False)
    assert original.identify(reader(loader('EZLoader', '')), strict=False) is None


def test_known_codes_from_cache(tmp_path, monkeypatch):
    from ezflash2 import gamedb
    monkeypatch.setattr(gamedb, 'data_dir', lambda: tmp_path)
    monkeypatch.setattr(gamedb, '_known', (None, None))
    assert gamedb.known_codes() is None
    (tmp_path / 'gamedb').mkdir()
    (tmp_path / 'gamedb' / 'no-intro.dat').write_text(
        'game (\n\tname "X"\n\tserial "BZME"\n\trom ( name "X.gba" size 1 crc 0 serial "BZME" )\n)\n',
        encoding='utf-8')
    assert gamedb.known_codes() == {'BZME'}


def test_detection_log_header_line():
    from ezflash2.cart import describe_header
    h = loader('EZLoader', '')[:0x100]
    line = describe_header(h, h)
    assert '"EZLoader"' in line and 'code ""' in line and 'logo ok' in line and 'checksum ok' in line
    bad = bytearray(h)
    bad[0xBD] ^= 1
    assert 'checksum BAD' in describe_header(bytes(bad), h) and 'UNSTABLE' in describe_header(bytes(bad), h)
