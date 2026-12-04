"""Where the app keeps its files, per system (Windows paths are the ones earlier versions used).

data_dir():      extracted original firmware, the EZLoader copy (not something to browse)
documents_dir(): the user's documents folder (snapshots and backups go in a folder there by default)
downloads_dir(): starting folder when asking for EZClient's ZIP
settings():      the app's QSettings

Portable copy (the Windows ZIP): a file named portable.txt next to the executable. Then the settings
(settings.ini), the data folder (data/) and, by default, snapshots and backups (backups/) all live in
the app's own folder, and nothing is written to the registry or the user's profile.
"""
import os
import pathlib
import sys

APP = 'EZFlash2Writer'
PORTABLE_MARKER = 'portable.txt'


def app_dir():
    """Folder of the executable in a packaged build; None when running from source."""
    if not getattr(sys, 'frozen', False):
        return None
    return pathlib.Path(sys.executable).resolve().parent


def portable():
    d = app_dir()
    return d is not None and (d / PORTABLE_MARKER).is_file()


def data_dir():
    if portable():
        return app_dir() / 'data'
    home = pathlib.Path.home()
    if sys.platform == 'win32':
        return pathlib.Path(os.environ.get('LOCALAPPDATA') or home) / APP
    if sys.platform == 'darwin':
        return home / 'Library' / 'Application Support' / APP
    return pathlib.Path(os.environ.get('XDG_DATA_HOME') or home / '.local' / 'share') / 'ezflash2-writer'


def settings():
    """QSettings: settings.ini in the app's folder when portable, the system's usual place otherwise."""
    from PySide6.QtCore import QSettings
    if portable():
        return QSettings(str(app_dir() / 'settings.ini'), QSettings.Format.IniFormat)
    return QSettings(APP, 'app')


def default_snap_dir():
    """Default folder for snapshots and backups."""
    if portable():
        return app_dir() / 'backups'
    return documents_dir() / APP


def _user_dir(name, xdg):
    home = pathlib.Path.home()
    if sys.platform.startswith('linux'):
        # xdg-user-dirs (localised names such as ~/Documentos)
        cfg = pathlib.Path(os.environ.get('XDG_CONFIG_HOME') or home / '.config') / 'user-dirs.dirs'
        try:
            for line in cfg.read_text(encoding='utf-8').splitlines():
                if line.startswith(f'XDG_{xdg}_DIR='):
                    value = line.split('=', 1)[1].strip().strip('"').replace('$HOME', str(home))
                    if value and pathlib.Path(value).is_dir():
                        return pathlib.Path(value)
        except OSError:
            pass
    p = home / name
    return p if p.is_dir() or sys.platform in ('win32', 'darwin') else home


def documents_dir():
    return _user_dir('Documents', 'DOCUMENTS')


def downloads_dir():
    return _user_dir('Downloads', 'DOWNLOAD')
