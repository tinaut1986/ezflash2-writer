"""Offline test of the release filtering and notes of ezflash2/updater.py. Run: python -m pytest tests/test_updater.py"""
import pathlib
import sys
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from ezflash2 import updater  # noqa: E402


def rel(tag, pre=False, draft=False, body=''):
    v = updater.parse_version(tag)
    assets = [{'name': updater.asset_name(v), 'browser_download_url': f'https://x/{tag}', 'size': 10}] if v else []
    return {'tag_name': tag, 'prerelease': pre, 'draft': draft, 'body': body, 'assets': assets,
            'html_url': f'https://github.com/r/releases/tag/{tag}'}


def test_updater():
    assert updater.parse_version('v1.2.3') == (1, 2, 3) and updater.parse_version('1.2') is None
    assert updater.parse_version('v1.2.3-rc1') is None
    listing = [rel('v0.5.0'), rel('v0.6.0'), rel('v0.7.0', pre=True), rel('v0.8.0', draft=True), rel('nightly'),
               {'tag_name': 'v0.6.1', 'prerelease': False, 'draft': False, 'body': '', 'assets': []}]
    stable = updater.newer(listing, (0, 5, 0), betas=False)
    assert [r['tag'] for r in stable] == ['v0.6.1', 'v0.6.0'], stable
    assert stable[0]['asset'] is None and stable[1]['asset'][1] == 'https://x/v0.6.0'
    withbetas = updater.newer(listing, (0, 5, 0), betas=True)
    assert [r['tag'] for r in withbetas] == ['v0.7.0', 'v0.6.1', 'v0.6.0'] and withbetas[0]['beta']
    assert updater.newer(listing, (0, 7, 0), betas=True) == []
    assert updater.newer({'message': 'Not Found'}, (0, 0, 0), betas=False) == []

    body = 'x\n<!-- ezf2-notes -->\n## What\'s new\n\n- **Original** carts\n- `EEPROM` saves\n<!-- /ezf2-notes -->\n## Changelog\n- a'
    assert updater.note_lines(updater.body_block(body)) == ['Original carts', 'EEPROM saves']
    assert updater.note_lines('# Title\nJust text') == ['Just text']
    name = updater.asset_name((1, 2, 3))
    assert name.startswith('EZFlash2Writer-1.2.3-') and name.endswith(('-win-x64-setup.exe', '.dmg', '-linux-x86_64.AppImage'))
