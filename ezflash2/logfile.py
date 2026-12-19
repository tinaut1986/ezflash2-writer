"""The window's log, also kept on disk so a user can send it: one file per run of the app in <folder>/logs,
named log-YYYYMMDD-HHMMSS.txt, each line with its time. A file stops growing at MAX_BYTES (a last line says
so), and only the KEEP newest files are kept: the older ones are deleted when a new run starts its file.
Writing never raises: a log that cannot be written must not stop the app."""
import datetime
import pathlib

KEEP = 10
MAX_BYTES = 1 << 20


def log_files(folder):
    """The run logs in folder, oldest first."""
    d = pathlib.Path(folder)
    return sorted(d.glob('log-*.txt')) if d.is_dir() else []


def prune(folder, keep=KEEP):
    files = log_files(folder)
    for p in files[:max(len(files) - keep, 0)]:
        try:
            p.unlink()
        except OSError:
            pass


class LogFile:
    def __init__(self, folder, header='', keep=KEEP, max_bytes=MAX_BYTES, now=datetime.datetime.now):
        self.folder = pathlib.Path(folder)
        self.header = header
        self.keep = keep
        self.max_bytes = max_bytes
        self.now = now
        self.path = None
        self.size = 0
        self.full = False
        self.broken = False

    def _open(self):
        self.folder.mkdir(parents=True, exist_ok=True)
        stamp = self.now().strftime('%Y%m%d-%H%M%S')
        path = self.folder / f'log-{stamp}.txt'
        n = 1
        while path.exists():
            n += 1
            path = self.folder / f'log-{stamp}-{n}.txt'
        self.path = path
        prune(self.folder, self.keep - 1)   # room for this run's file
        if self.header:
            self._write(self.header.rstrip() + '\n')

    def _write(self, text):
        data = text.encode('utf-8')
        with open(self.path, 'ab') as f:
            f.write(data)
        self.size += len(data)

    def append(self, text):
        if self.broken or self.full:
            return
        try:
            if self.path is None:
                self._open()
            stamp = self.now().strftime('%H:%M:%S')
            lines = ''.join(f'{stamp} {line}\n' for line in text.rstrip().splitlines() or [''])
            if self.size + len(lines.encode('utf-8')) > self.max_bytes:
                self._write(f'{stamp} (log full: {self.max_bytes} bytes; the rest is only in the window)\n')
                self.full = True
                return
            self._write(lines)
        except OSError:
            self.broken = True
