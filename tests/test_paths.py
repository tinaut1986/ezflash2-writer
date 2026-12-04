"""Offline test of the portable copy (ezflash2/paths.py): a portable.txt next to the executable keeps the
settings, the data folder and the default backup folder inside the app's folder, and turns off the
self-installing update. Run: python -m pytest tests/test_paths.py"""
import pathlib
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from ezflash2 import paths, updater  # noqa: E402


@pytest.fixture
def frozen_app(tmp_path, monkeypatch):
    """A packaged app living in tmp_path/app."""
    app = tmp_path / 'app'
    app.mkdir()
    monkeypatch.setattr(sys, 'frozen', True, raising=False)
    monkeypatch.setattr(sys, 'executable', str(app / 'EZFlash2Writer.exe'))
    return app


def test_from_source_is_not_portable():
    assert getattr(sys, 'frozen', False) is False
    assert paths.app_dir() is None and not paths.portable()


def test_installed_copy_uses_the_usual_places(frozen_app):
    assert not paths.portable()
    assert frozen_app not in paths.data_dir().parents
    assert frozen_app not in paths.default_snap_dir().parents


def test_portable_copy_keeps_everything_in_its_folder(frozen_app, monkeypatch):
    (frozen_app / paths.PORTABLE_MARKER).write_text('portable', encoding='utf-8')
    assert paths.portable()
    assert paths.data_dir() == frozen_app / 'data'
    assert paths.default_snap_dir() == frozen_app / 'backups'
    # the portable ZIP is never replaced by the installer
    monkeypatch.setattr(sys, 'platform', 'win32')
    assert not updater.can_install()


def test_portable_settings_file(frozen_app):
    pytest.importorskip('PySide6.QtCore')
    (frozen_app / paths.PORTABLE_MARKER).write_text('portable', encoding='utf-8')
    s = paths.settings()
    s.setValue('language', 'en')
    s.sync()
    assert pathlib.Path(s.fileName()) == frozen_app / 'settings.ini'
    assert 'language=en' in (frozen_app / 'settings.ini').read_text(encoding='utf-8')
