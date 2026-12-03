"""Safety snapshots of erase blocks before an edit, and putting them back."""
import datetime
import json
import pathlib

from .addgame import AddGameError
from .flash import ERASE, rewrite_block
from .i18n import tr


# --- snapshots -----------------------------------------------------------------------------------

def snapshot(cart, blocks, out_dir, label, with_sram=False, progress=None):
    """Save the given 128 KiB erase blocks (read twice and compared) so an edit can be undone; optionally
    the SRAM too (also read twice)."""
    stamp = datetime.datetime.now().strftime('%Y-%m-%d_%H%M%S')
    out = pathlib.Path(out_dir) / f'ezflash2-instantanea-{stamp}'
    out.mkdir(parents=True, exist_ok=False)
    manifest = {'label': label, 'blocks': []}
    for b in sorted(set(blocks)):
        a = cart.read(b * ERASE, ERASE)
        if a != cart.read(b * ERASE, ERASE):
            raise AddGameError(tr('El bloque {block} no se lee igual dos veces; no se hace nada.', block=f'0x{b:X}'))
        name = f'block_{b:04X}.bin'
        (out / name).write_bytes(a)
        manifest['blocks'].append({'block': b, 'offset': b * ERASE, 'file': name})
    if with_sram:
        S, tell = cart.SRAM_BYTES, progress or (lambda *_: None)
        phase = tr('Instantánea de la SRAM')
        s = cart.read_sram(lambda n: tell(n, 2 * S, phase))
        if s != cart.read_sram(lambda n: tell(S + n, 2 * S, phase)):
            raise AddGameError(tr('La SRAM no se ha leído igual dos veces; no se ha escrito nada.'))
        (out / 'sram.bin').write_bytes(s)
        manifest['sram'] = 'sram.bin'
    (out / 'instantanea.json').write_text(json.dumps(manifest, indent=2))
    return out


def snapshot_from_image(image, blocks, out_dir, label, sram=None):
    """Like snapshot(), from an image that was already read twice and compared; optionally with the SRAM."""
    stamp = datetime.datetime.now().strftime('%Y-%m-%d_%H%M%S')
    out = pathlib.Path(out_dir) / f'ezflash2-instantanea-{stamp}'
    out.mkdir(parents=True, exist_ok=False)
    manifest = {'label': label, 'blocks': []}
    for b in sorted(set(blocks)):
        name = f'block_{b:04X}.bin'
        (out / name).write_bytes(image[b * ERASE:(b + 1) * ERASE])
        manifest['blocks'].append({'block': b, 'offset': b * ERASE, 'file': name})
    if sram is not None:
        (out / 'sram.bin').write_bytes(sram)
        manifest['sram'] = 'sram.bin'
    (out / 'instantanea.json').write_text(json.dumps(manifest, indent=2))
    return out


def list_snapshots(snap_dir):
    """Snapshot folders made by this app, oldest first (the timestamp is in the name)."""
    d = pathlib.Path(snap_dir)
    if not d.is_dir():
        return []
    return sorted(p for p in d.glob('ezflash2-instantanea-*') if (p / 'instantanea.json').is_file())


def prune_snapshots(snap_dir, keep):
    """Delete all but the newest `keep` snapshots. Returns the folders removed."""
    import shutil
    snaps = list_snapshots(snap_dir)
    old = snaps[:-keep] if keep > 0 else snaps
    for p in old:
        shutil.rmtree(p, ignore_errors=True)
    return old


def describe_snapshot(folder):
    manifest = json.loads((pathlib.Path(folder) / 'instantanea.json').read_text())
    return manifest.get('label', ''), len(manifest['blocks']), 'sram' in manifest


def restore_snapshot(cart, folder, progress=None):
    """Write the blocks (and the SRAM, if saved) of a snapshot back; only blocks that differ are rewritten."""
    folder = pathlib.Path(folder)
    manifest = json.loads((folder / 'instantanea.json').read_text())
    changed = 0
    total = len(manifest['blocks'])
    if 'sram' in manifest:
        sram = (folder / manifest['sram']).read_bytes()
        if cart.read_sram() != sram:
            cart.write_sram(0, sram)
            changed += 1
    for n, e in enumerate(manifest['blocks']):
        data = (folder / e['file']).read_bytes()
        changed += rewrite_block(cart, e['block'], data)
        if progress:
            progress(n + 1, total, tr('Restaurando'))
    return changed

