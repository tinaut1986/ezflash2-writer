"""Every text the app translates has an English version, none is left over, and the {placeholders} match
(tools/i18n_keys.py). Run: python -m pytest tests/test_i18n.py"""
import pathlib
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent


def test_english_locale_is_complete():
    r = subprocess.run([sys.executable, str(ROOT / 'tools' / 'i18n_keys.py'), str(ROOT / 'ezflash2' / 'locale' / 'en.json')],
                       capture_output=True, text=True, encoding='utf-8', errors='replace')
    assert r.returncode == 0, r.stderr
    summary = [line for line in r.stdout.splitlines() if ' keys, ' in line]
    assert summary and summary[-1].endswith(' 0 missing, 0 unused, 0 placeholder mismatches'), r.stdout[-2000:]
