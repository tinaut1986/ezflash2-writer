"""Self-update from GitHub Releases, the same scheme as llm-browser.

A vX.Y.Z tag builds the packages and publishes a Release (.github/workflows/build-release.yml); a tag on an
unmerged release/* branch is a beta (pre-release). The app looks at the releases newer than itself:
- Windows (installer) downloads the new setup and, when the user says so, runs it with /SILENT: the setup
  closes the app, installs over it and starts it again.
- Linux AppImage downloads the new AppImage and puts it in place of the running one ($APPIMAGE).
- macOS (unsigned), the portable Windows ZIP and anything run from source only say a new version exists and
  open its page (a portable copy is not replaced by the installer, which would install it elsewhere).

Release notes: docs/release-notes/vX.Y.Z.md (English) and vX.Y.Z.<lang>.md, read from main on GitHub (so a
translation can be fixed after publishing), then from the tag (a beta not merged yet), then the English block
between <!-- ezf2-notes --> marks in the release body.

Network code only; the window is update_dialog.py."""
import json
import os
import platform
import re
import ssl
import subprocess
import sys
import tempfile
import urllib.request

from . import __version__, paths

REPO = 'tinaut1986/ezflash2-writer'
API = f'https://api.github.com/repos/{REPO}/releases?per_page=30'
RAW = f'https://raw.githubusercontent.com/{REPO}'
PAGE = f'https://github.com/{REPO}/releases'


def parse_version(tag):
    m = re.fullmatch(r'v?(\d+)\.(\d+)\.(\d+)', str(tag or '').strip())
    return tuple(int(x) for x in m.groups()) if m else None


def current_version():
    return parse_version(__version__.split('-')[0]) or (0, 0, 0)


def frozen():
    return bool(getattr(sys, 'frozen', False))


def can_install():
    """True where the app can replace itself: the Windows installer build and the Linux AppImage."""
    if not frozen() or paths.portable():
        return False
    return sys.platform == 'win32' or (sys.platform.startswith('linux') and bool(os.environ.get('APPIMAGE')))


def asset_name(version):
    v = '.'.join(map(str, version))
    if sys.platform == 'win32':
        return f'EZFlash2Writer-{v}-win-x64-setup.exe'
    if sys.platform == 'darwin':
        return f'EZFlash2Writer-{v}-mac-{"arm64" if platform.machine() == "arm64" else "x64"}.dmg'
    return f'EZFlash2Writer-{v}-linux-x86_64.AppImage'


def _context():
    try:
        import certifi                      # the frozen app has no system CA bundle on Linux/macOS
        return ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        return ssl.create_default_context()


def _get(url, accept=None, timeout=20):
    req = urllib.request.Request(url, headers={'User-Agent': f'EZFlash2Writer/{__version__}',
                                               **({'Accept': accept} if accept else {})})
    with urllib.request.urlopen(req, timeout=timeout, context=_context()) as r:
        return r.read()


def releases():
    """Published releases from the GitHub API (raises OSError / ValueError if it cannot get them)."""
    return json.loads(_get(API, 'application/vnd.github+json'))


def newer(release_list, current, betas):
    """Releases newer than `current`, newest first: stable ones only, or also betas.
    -> [{version, tag, beta, body, asset: (name, url, size) or None, page}]"""
    out = []
    for r in release_list if isinstance(release_list, list) else []:
        v = parse_version(r.get('tag_name'))
        if not v or r.get('draft') or (r.get('prerelease') and not betas) or v <= current:
            continue
        want = asset_name(v)
        asset = next(((a['name'], a['browser_download_url'], a.get('size', 0)) for a in r.get('assets', [])
                      if a.get('name') == want), None)
        out.append({'version': v, 'tag': r['tag_name'], 'beta': bool(r.get('prerelease')), 'body': r.get('body') or '',
                    'asset': asset, 'page': r.get('html_url') or f'{PAGE}/tag/{r["tag_name"]}'})
    return sorted(out, key=lambda x: x['version'], reverse=True)


def note_lines(md):
    """The "- ..." lines of some notes (without Markdown marks); the text lines if there are no bullets."""
    lines = [x.strip() for x in str(md or '').splitlines() if x.strip()]
    bullets = [x[2:] for x in lines if re.match(r'[-*] ', x)]
    picked = bullets or [x for x in lines if not x.startswith('#')]
    return [re.sub(r'[*`]', '', x).strip() for x in picked if x.strip()]


def body_block(body):
    m = re.search(r'<!-- ezf2-notes -->(.*?)<!-- /ezf2-notes -->', body or '', re.S)
    return m.group(1) if m else ''


def notes(rel, lang):
    """(lines, translated) for one release in the app's language."""
    if lang != 'en':
        name = f'docs/release-notes/{rel["tag"]}.{lang}.md'
        for ref in ('main', rel['tag']):
            try:
                lines = note_lines(_get(f'{RAW}/{ref}/{name}', timeout=10).decode('utf-8'))
                if lines:
                    return lines, True
            except (OSError, ValueError):
                pass
    return note_lines(body_block(rel['body'])), lang == 'en'


def download(url, size, progress=None, cancelled=None):
    """Download to a temporary file and return its path. progress(done, total)."""
    req = urllib.request.Request(url, headers={'User-Agent': f'EZFlash2Writer/{__version__}'})
    suffix = os.path.splitext(url)[1] or '.bin'
    fd, path = tempfile.mkstemp(prefix='ezflash2-update-', suffix=suffix)
    done = 0
    try:
        with os.fdopen(fd, 'wb') as f, urllib.request.urlopen(req, timeout=60, context=_context()) as r:
            total = int(r.headers.get('Content-Length') or size or 0)
            while True:
                if cancelled and cancelled():
                    raise OSError('cancelled')
                chunk = r.read(256 * 1024)
                if not chunk:
                    break
                f.write(chunk)
                done += len(chunk)
                if progress:
                    progress(done, total)
        if size and done != size:
            raise OSError(f'download incomplete ({done} of {size} bytes)')
        return path
    except BaseException:
        try:
            os.remove(path)
        except OSError:
            pass
        raise


def install(path):
    """Start installing the downloaded update; the caller then quits the app.
    Windows: the setup runs silently (its own progress window), closes the app if needed and starts it again.
    Linux AppImage: the file replaces the running AppImage and the new one is started."""
    if sys.platform == 'win32':
        subprocess.Popen([path, '/SILENT', '/SUPPRESSMSGBOXES', '/NORESTART'], close_fds=True)
        return
    target = os.environ['APPIMAGE']
    os.chmod(path, 0o755)
    staged = target + '.new'
    import shutil
    shutil.move(path, staged)
    os.replace(staged, target)
    subprocess.Popen([target], close_fds=True, start_new_session=True)
