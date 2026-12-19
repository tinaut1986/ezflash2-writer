"""The on-disk copy of the window's log: one file per run, size cap, only the newest files kept."""
import datetime
import itertools

from ezflash2.logfile import LogFile, log_files


def clock():
    t = itertools.count()
    base = datetime.datetime(2026, 12, 19, 10, 0, 0)
    return lambda: base + datetime.timedelta(seconds=next(t))


def test_one_file_per_run_with_header_and_times(tmp_path):
    log = LogFile(tmp_path, 'EZ-Flash II Writer 0.7.7', now=clock())
    assert log_files(tmp_path) == []          # nothing written until the first line
    log.append('Detection: header ok\nsecond line')
    text = log.path.read_text(encoding='utf-8').splitlines()
    assert text[0] == 'EZ-Flash II Writer 0.7.7'
    assert text[1].endswith(' Detection: header ok') and text[2].endswith(' second line')


def test_keeps_only_the_newest_files(tmp_path):
    for i in range(12):
        (tmp_path / f'log-20261201-0000{i:02d}.txt').write_text('old')
    log = LogFile(tmp_path, keep=10, now=clock())
    log.append('new run')
    files = log_files(tmp_path)
    assert len(files) == 10 and files[-1] == log.path
    assert (tmp_path / 'log-20261201-000000.txt').exists() is False


def test_stops_at_the_size_cap(tmp_path):
    log = LogFile(tmp_path, max_bytes=200, now=clock())
    for _ in range(20):
        log.append('x' * 30)
    data = log.path.read_text(encoding='utf-8')
    assert len(data.encode()) < 300 and 'log full' in data


def test_unwritable_folder_does_not_raise(tmp_path):
    f = tmp_path / 'file'
    f.write_text('')
    log = LogFile(f / 'logs')
    log.append('line')
    assert log.broken
