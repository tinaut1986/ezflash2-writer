"""Safety snapshots of erase blocks before an edit, and putting them back; putting a full backup back."""
import datetime
import hashlib
import json
import pathlib

from .addgame import AddGameError
from .flash import ERASE, WRITABLE, rewrite_block
from .i18n import tr


# --- snapshots -----------------------------------------------------------------------------------

def _new_folder(out_dir):
    """A new snapshot folder named after the time; a second one in the same second gets -2, -3... (it still
    sorts after the first, which list_snapshots and journal.pending rely on)."""
    stamp = datetime.datetime.now().strftime('%Y-%m-%d_%H%M%S')
    base = pathlib.Path(out_dir) / f'ezflash2-instantanea-{stamp}'
    base.parent.mkdir(parents=True, exist_ok=True)
    for n in range(1, 100):
        out = base if n == 1 else base.with_name(f'{base.name}-{n}')
        try:
            out.mkdir()
            return out
        except FileExistsError:
            continue
    raise FileExistsError(str(base))


def snapshot(cart, blocks, out_dir, label, with_sram=False, progress=None):
    """Save the given 128 KiB erase blocks (read twice and compared) so an edit can be undone; optionally
    the SRAM too (also read twice)."""
    out = _new_folder(out_dir)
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
    out = _new_folder(out_dir)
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


def snapshot_of(blocks, out_dir, label, sram=None):
    """Like snapshot(), from blocks already read twice and compared ({block: bytes}); optionally the SRAM."""
    out = _new_folder(out_dir)
    manifest = {'label': label, 'blocks': []}
    for b in sorted(blocks):
        name = f'block_{b:04X}.bin'
        (out / name).write_bytes(blocks[b])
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


# --- full backups (backup.backup) -------------------------------------------------------------------

def load_backup(folder, cart_bytes, sram_bytes):
    """Read a full backup folder (cart.bin, sram.bin, contents.json) and check it before anything is written:
    sizes, and the hash in contents.json if there is one. Returns (image, sram or None, number of games)."""
    folder = pathlib.Path(folder)
    f = folder / 'cart.bin'
    if not f.is_file():
        raise AddGameError(tr('Esa carpeta no es una copia completa de esta app (falta cart.bin).'))
    image = f.read_bytes()
    if not image or len(image) % ERASE or len(image) > cart_bytes:
        raise AddGameError(tr('cart.bin no tiene un tamaño válido ({n} bytes).', n=len(image)))
    games = None
    meta = folder / 'contents.json'
    if meta.is_file():
        info = json.loads(meta.read_text())
        if info.get('sha1') and hashlib.sha1(image).hexdigest() != info['sha1']:
            raise AddGameError(tr('cart.bin no coincide con el resumen de contents.json: el archivo está dañado.'))
        games = sum(1 for it in info.get('items', [])[1:] if not it.get('gap'))
    sram = None
    s = folder / 'sram.bin'
    if s.is_file():
        sram = s.read_bytes()
        if len(sram) != sram_bytes:
            raise AddGameError(tr('sram.bin no tiene un tamaño válido ({n} bytes).', n=len(sram)))
    return image, sram, games


def restore_backup(cart, folder, snap_dir, cart_bytes, progress=None, cancelled=lambda: False):
    """Put a full backup back on the cart: compare block by block, keep a snapshot of the blocks (and the
    SRAM) that will change, then rewrite only those, each verified, and the SRAM.

    Cancelling is possible while comparing; once writing has begun it goes on to the end (a half-restored
    cart is worse than a slow one; the snapshot can undo it all). Returns {'blocks', 'sram', 'snapshot'}."""
    image, sram, _ = load_backup(folder, cart_bytes, cart.SRAM_BYTES)
    tell = progress or (lambda *_: None)
    nblocks = len(image) // ERASE
    differ = []
    for b in range(nblocks):
        if cancelled():
            raise AddGameError(tr('Cancelado.'))
        if cart.read(b * ERASE, ERASE) != image[b * ERASE:(b + 1) * ERASE]:
            differ.append(b)
        tell(b + 1, nblocks, tr('Comparando con la copia'))
    past = [b for b in differ if (b + 1) * ERASE > WRITABLE]
    if past:
        raise AddGameError(tr('La copia es distinta de la tarjeta más allá de los primeros 32 MB ({n} bloque(s)), y la '
                              'app todavía no sabe grabar ahí. No se ha escrito nada.', n=len(past)))
    sram_differs = sram is not None and cart.read_sram() != sram
    if not differ and not sram_differs:
        return {'blocks': 0, 'sram': False, 'snapshot': None}
    if cancelled():
        raise AddGameError(tr('Cancelado.'))
    snap = snapshot(cart, differ, snap_dir, tr('antes de restaurar la copia completa'), with_sram=sram_differs,
                    progress=progress)
    for n, b in enumerate(differ):
        rewrite_block(cart, b, image[b * ERASE:(b + 1) * ERASE])
        tell(n + 1, len(differ), tr('Restaurando'))
    if sram_differs:
        cart.write_sram(0, sram, progress=progress)
        if cart.read_sram() != sram:
            raise AddGameError(tr('La SRAM no coincide con la copia tras escribirla.'))
    return {'blocks': len(differ), 'sram': sram_differs, 'snapshot': snap}

