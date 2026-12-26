"""Carts of a type never tried for real: named, only written after the user agrees, and after a full backup.
Run: python -m pytest tests/test_support.py"""
import os
import types
import urllib.parse

import pytest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from ezflash2 import support  # noqa: E402
from ezflash2.backup import BackupError  # noqa: E402
from ezflash2.cart import MIB  # noqa: E402


def cart(ident=None, mib=32):
    c = types.SimpleNamespace(driver=object() if ident else None, flash_id=ident, size=mib * MIB, closed=False)
    c.close = lambda: setattr(c, 'closed', True)
    return c


def test_only_the_owners_cart_is_tested():
    assert support.is_tested(support.key(cart()))
    for c in (cart(mib=64), cart(mib=128), cart(0x18188989), cart(0x01010C0C), cart(0x1C2A1C2A)):
        assert not support.is_tested(support.key(c))


def test_names():
    assert support.name(support.key(cart(mib=64))) == 'AMD, 512 Mbit'
    assert support.name(support.key(cart(0x18188989))) == 'Intel, 256 Mbit'


def test_report_has_no_log_in_the_address_and_hides_the_home_folder():
    q = urllib.parse.parse_qs(urllib.parse.urlsplit(support.report_url('1.2.3', '18188989-256', 'save: OK')).query)
    assert q['template'] == ['cart-report.yml'] and q['cart'] == ['Intel, 256 Mbit (18188989-256)']
    assert q['result'] == ['save: OK'] and 'log' not in q
    assert support.report_log(r'in C:\Users\me\Docs', r'C:\Users\me') == r'in ~\Docs'
    assert len(support.report_log('x' * 99999)) == support.LOG_CHARS


@pytest.fixture
def worker(monkeypatch, tmp_path):
    gui = pytest.importorskip('ezflash2.gui')
    w = gui.Worker()
    w.snap_dir, w.made, w.keys = str(tmp_path), [], []
    monkeypatch.setattr(gui, 'backup', lambda d, size, **kw: w.made.append(size) or d)
    w.backed_up.connect(w.keys.append)
    return w


def use(w, c):
    w._open_for_write = lambda: c
    return w


def test_tested_cart_needs_nothing(worker):
    use(worker, cart())._open_for_edit()
    assert worker.made == []


def test_untested_cart_is_not_written_without_agreeing(worker):
    c = cart(0x18188989)
    with pytest.raises(BackupError):
        use(worker, c)._open_for_edit()
    assert c.closed and worker.made == []


def test_untested_cart_gets_one_full_backup(worker):
    worker.accepted = frozenset({'18188989-256'})
    use(worker, cart(0x18188989))._open_for_edit()
    use(worker, cart(0x18188989))._open_for_edit()
    assert worker.made == [32 * MIB] and worker.keys == ['18188989-256']


def test_nothing_is_written_if_the_backup_fails(worker, monkeypatch):
    from ezflash2 import gui

    def fail(*a, **kw):
        raise BackupError('x')
    monkeypatch.setattr(gui, 'backup', fail)
    worker.accepted = frozenset({'18188989-256'})
    c = cart(0x18188989)
    with pytest.raises(BackupError):
        use(worker, c)._open_for_edit()
    assert c.closed and worker.keys == []


@pytest.mark.parametrize('job, arg', [('save', (None, '', True, '')), ('loader', ''), ('restore', ''),
                                      ('restore_backup', ('', ''))])
def test_every_job_that_edits_is_guarded(worker, job, arg):
    c = cart(0x18188989)
    with pytest.raises(BackupError):
        getattr(use(worker, c), 'job_' + job)(arg)
    assert c.closed
