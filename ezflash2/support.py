"""Which carts have been tried for real, and the report a user can send about the others.

Every cart the app can write is either in TESTED or untested: written the way EZClient does it, compared with
EZClient in a simulator (docs/ezclient-models.md), but never tried on a real cart. The window marks those,
asks before the first write and makes a full backup first. When somebody confirms one, add its key to TESTED
(the key is in the report) and to the table in the README."""
import platform
import urllib.parse

from . import chips
from .cart import MIB

TESTED = {'AMD-256'}        # the owner's EZ2 256 Mbit
REPORT_URL = 'https://github.com/tinaut1986/ezflash2-writer/issues/new'
LOG_CHARS = 50000           # a GitHub issue holds 65536 characters
_NAMES = {'amd': 'AMD', 'amd1': 'AMD', 'intel': 'Intel', 'sharp': 'Sharp', 'st': 'ST', 'eon': 'EON'}


def key(cart):
    """The cart's type: its flash ID ('AMD' for the usual pair, which has no driver) and its size in Mbit."""
    ident = f'{cart.flash_id:08X}' if cart.driver else 'AMD'
    return f'{ident}-{cart.size // MIB * 8}'


def is_tested(k):
    return k in TESTED


def name(k):
    """'Intel, 256 Mbit' for a key."""
    ident, mbit = k.rsplit('-', 1)
    if ident != 'AMD':
        fam = chips.family(int(ident, 16))[0]
        ident = _NAMES.get(fam, ident)
    return f'{ident}, {mbit} Mbit'


def backup_minutes(size):
    """How long a full backup takes, about: two reads at 195 KiB/s."""
    return max(1, round(2 * size / (195 * 1024) / 60))


def report_url(version, k=None, result=''):
    """A new issue with the cart report form (.github/ISSUE_TEMPLATE/cart-report.yml) filled in. The log never
    goes in the address: the user pastes it."""
    cart = f'{name(k)} ({k})' if k else 'not recognised'
    return REPORT_URL + '?' + urllib.parse.urlencode({
        'template': 'cart-report.yml', 'title': f'Cart report: {cart}', 'cart': cart, 'version': version,
        'system': f'{platform.system()} {platform.release()}', 'result': result})


def report_log(text, home=''):
    """The end of the log, without the user's folder name."""
    for h in {home, home.replace('\\', '/')} - {''}:
        text = text.replace(h, '~')
    return text[-LOG_CHARS:]
