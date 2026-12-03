"""Translations. Source strings are Spanish; ezflash2/locale/<code>.json maps them to other languages.

    tr('Grabador listo')                          -> 'Writer ready' when English is active
    tr('Quitando «{name}»…', name=n)              -> placeholders are filled after translating

A missing translation falls back to the Spanish text, so the app never breaks. To add a language,
add locale/<code>.json (same keys as en.json) and list it in LANGUAGES.
"""
import json
import pathlib

LANGUAGES = [('es', 'Español'), ('en', 'English'), ('fr', 'Français'), ('de', 'Deutsch'), ('it', 'Italiano'),
             ('pt', 'Português')]
_LOCALE = pathlib.Path(__file__).resolve().parent / 'locale'
_table = {}
_lang = 'es'


def current_language():
    return _lang


def set_language(code):
    global _table, _lang
    _lang = code
    _table = {}
    if code != 'es':
        f = _LOCALE / f'{code}.json'
        if f.is_file():
            _table = json.loads(f.read_text(encoding='utf-8'))


def language():
    return _lang


def tr(text, **kw):
    s = _table.get(text, text)
    return s.format(**kw) if kw else s
