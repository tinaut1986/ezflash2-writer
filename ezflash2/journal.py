"""A note in the snapshot folder while a write to the cart is running, so a write that was cut (the writer
hung or was unplugged, the app was closed or crashed) is known the next time the cart is ready.

Every edit takes its snapshots before it writes, so the snapshots made since the note began hold the cart as
it was before: putting them back, newest first, undoes whatever part of the write got done. A cut snapshot
restore made no snapshot of its own; it is undone by running it again.
"""
import datetime
import json
import pathlib

from . import edit

NAME = 'escritura-pendiente.json'
STAMP = '%Y-%m-%d_%H%M%S'           # as in the snapshot folders' names


def _path(snap_dir):
    return pathlib.Path(snap_dir) / NAME


def begin(snap_dir, job, label, redo=None, now=None):
    """Note that a write starts. redo: for a snapshot restore, the snapshot to run again."""
    p = _path(snap_dir)
    p.parent.mkdir(parents=True, exist_ok=True)
    stamp = (now or datetime.datetime.now()).strftime(STAMP)
    p.write_text(json.dumps({'job': job, 'label': label, 'start': stamp, 'redo': str(redo) if redo else None},
                            indent=2), encoding='utf-8')


def end(snap_dir):
    """The write finished (or nothing was left to undo): drop the note."""
    _path(snap_dir).unlink(missing_ok=True)


def pending(snap_dir):
    """The note of a write that did not finish, with the snapshots made since it began (newest first), or
    None. A note with nothing to undo (the write stopped before taking its first snapshot, so before it
    wrote anything) is dropped here."""
    p = _path(snap_dir)
    if not p.is_file():
        return None
    try:
        note = json.loads(p.read_text(encoding='utf-8'))
        start = note['start']
    except (OSError, ValueError, KeyError):
        p.unlink(missing_ok=True)
        return None
    snaps = [s for s in edit.list_snapshots(snap_dir) if s.name[len('ezflash2-instantanea-'):] >= start]
    note['snapshots'] = list(reversed(snaps))
    if not note['snapshots'] and not note.get('redo'):
        p.unlink(missing_ok=True)
        return None
    return note


def undo(cart, note, progress=None):
    """Put the cart back as it was before the cut write. Returns the number of blocks (and SRAM) rewritten."""
    if note.get('redo'):
        return edit.restore_snapshot(cart, note['redo'], progress=progress)
    return sum(edit.restore_snapshot(cart, s, progress=progress) for s in note['snapshots'])
