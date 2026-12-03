"""Every text the app translates has a version in each language of i18n.LANGUAGES, none is left over, and the
{placeholders} match (tools/i18n_keys.py). Run: python -m pytest tests/test_i18n.py"""
import pathlib
import subprocess
import sys

import pytest

from ezflash2.i18n import LANGUAGES

ROOT = pathlib.Path(__file__).resolve().parent.parent
LOCALE = ROOT / 'ezflash2' / 'locale'


@pytest.mark.parametrize('code', [code for code, _ in LANGUAGES if code != 'es'])
def test_locale_is_complete(code):
    r = subprocess.run([sys.executable, str(ROOT / 'tools' / 'i18n_keys.py'), str(LOCALE / f'{code}.json')],
                       capture_output=True, text=True, encoding='utf-8', errors='replace')
    assert r.returncode == 0, r.stdout[-2000:] + r.stderr
    summary = [line for line in r.stdout.splitlines() if ' keys, ' in line]
    assert summary and summary[-1].endswith(' 0 missing, 0 unused, 0 placeholder mismatches'), r.stdout[-2000:]


def test_every_locale_file_is_listed():
    assert sorted(p.stem for p in LOCALE.glob('*.json')) == sorted(code for code, _ in LANGUAGES if code != 'es')
