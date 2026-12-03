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
from .cart import walk
from .flash import ERASE
from .i18n import tr
from .own_loader import SETTINGS_OFFSET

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


def _before(note):
    """The cart as it was before the cut write, as far as the snapshots know it: {block: bytes} and the SRAM
    (or None). Older snapshots win where they overlap: they are what undo() leaves in place last."""
    folders = [pathlib.Path(note['redo'])] if note.get('redo') else note['snapshots']
    blocks, sram = {}, None
    for folder in folders:                      # newest first
        manifest = json.loads((folder / 'instantanea.json').read_text())
        for e in manifest['blocks']:
            blocks[e['block']] = (folder / e['file']).read_bytes()
        if 'sram' in manifest:
            sram = (folder / manifest['sram']).read_bytes()
    return blocks, sram


def assess(cart, note, progress=None):
    """What the cut write left on the cart, compared with its snapshots (reads only):

    'same'  the cart is as it was before: nothing to undo;
    'free'  only space after the end of the list changed (leftovers of a game being added): the list, the
            loader and the saves are as before, so leaving it is harmless;
    'list'  the list area (games, loader, names) or the saves changed: the cart may be broken; undo it.
    For a cut snapshot restore, 'before' means the snapshot being restored."""
    blocks, sram = _before(note)
    now, total = {}, len(blocks)
    for n, b in enumerate(sorted(blocks)):
        data = cart.read(b * ERASE, ERASE)
        if data != blocks[b]:
            now[b] = data
        if progress:
            progress(n + 1, total, tr('Comparando con la instantánea'))
    sram_now = cart.read_sram() if sram is not None else None
    sram_changed = sram is not None and sram_now != sram
    if not now and not sram_changed:
        return {'state': 'same', 'blocks': 0, 'sram': False}

    def read_before(off):
        b = off // ERASE
        if b in blocks and off % ERASE + 256 <= ERASE:
            return blocks[b][off % ERASE:off % ERASE + 256]
        return cart.read(off, 256)
    items = walk(read_before)
    # no list before (it could not be read): every change counts as one in the list
    end = items[-1].offset + items[-1].size if items else 1 << 30
    in_list = any(now[b][:max(0, end - b * ERASE)] != blocks[b][:max(0, end - b * ERASE)] for b in now)
    # the saves of the listed games come first in the SRAM; what is after them belongs to no game yet
    saves_end = sum(it.save_units for it in items[1:]) * 0x1000 if items else len(sram or b'')
    in_saves = sram_changed and (sram_now[:saves_end] != sram[:saves_end]       # and the menu's own settings:
                                 or sram_now[SETTINGS_OFFSET:] != sram[SETTINGS_OFFSET:])
    return {'state': 'list' if in_list or in_saves else 'free', 'blocks': len(now), 'sram': sram_changed}


def undo(cart, note, progress=None):
    """Put the cart back as it was before the cut write. Returns the number of blocks (and SRAM) rewritten."""
    if note.get('redo'):
        return edit.restore_snapshot(cart, note['redo'], progress=progress)
    return sum(edit.restore_snapshot(cart, s, progress=progress) for s in note['snapshots'])
