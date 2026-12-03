"""Pending changes: the cart's list as it will be, edited in memory, and written in one go by save.py.

A Draft starts from the list read from the cart and holds one Entry per item after the loader: games on the
cart, free gaps, and games still to be written. Every edit (add, remove, move, rename, replace, import a save,
compact) only changes the entries, so it is instant and can be undone; nothing touches the cart until
save.py works out what has to change and writes it.

The entries are kept the way the cart's list must be: one after the other, each with its size (32 KiB units)
and its save units (4 KiB, its save follows the saves of the items before it), and never a gap at the end.
Removing leaves a gap of the same size and save units, and adding fills the best-fitting gap, so whatever is
not touched keeps its place on the cart and in the SRAM: saving then rewrites only what changed.
"""
import copy
import re
from dataclasses import dataclass, field

from . import own_loader
from .addgame import CART_BYTES, SRAM_UNITS, AddGameError
from .gaps import GAP_CODE, GAP_NAME, GAP_TITLE, is_gap
from .i18n import tr

NAME_MAX = 30


def clean_name(name):
    """A menu name as the loaders show it: printable ASCII, at most 30 characters."""
    return re.sub(r'[^ -~]', '', name).strip()[:NAME_MAX]


@dataclass
class Entry:
    kind: str                   # 'cart' (a game on the cart), 'gap' (free space) or 'new' (to be written)
    size: int                   # bytes, a multiple of 32 KiB
    units: int                  # save units (4 KiB) this item owns in the SRAM
    name: str                   # menu name
    title: str
    code: str
    src: object = None          # the cart Item it comes from ('cart', and gaps that were already there)
    src_index: int = None       # its index in the list read from the cart
    src_save: int = None        # where its save is in the SRAM now (bytes), for 'cart'
    game: object = None         # addgame.PreparedGame, for 'new'
    save: object = None         # None: as it is; 'empty'; 'keep' (a replaced game's save: from src_save); bytes
    notes: set = field(default_factory=set)   # what changed, for the list: 'name', 'save', 'new', 'moved'
    replaces: tuple = None      # ('new') the game on the cart it takes the place of: (index in the cart's list, name)

    @property
    def is_gap(self):
        return self.kind == 'gap'


class Draft:
    def __init__(self, items, names, size=CART_BYTES):
        """items: the cart's list (cart.Item, item 0 the loader); names: the menu names of items[1:]; size: the
        cart's flash (bigger carts: cart.EZCart.size)."""
        if items and own_loader.is_own(items[0]):
            size = min(size, own_loader.SEES)       # its menu does not reach further
        self.size = size
        self.base = list(items)
        self.base_names = [names[k - 1] if k - 1 < len(names) else it.title for k, it in enumerate(items[1:], 1)]
        self.loader = items[0]
        self.entries = []
        save = 0
        for k, it in enumerate(items[1:], 1):
            name = names[k - 1] if k - 1 < len(names) else it.title
            kind = 'gap' if is_gap(it) else 'cart'
            self.entries.append(Entry(kind, it.size, it.save_units, GAP_NAME if kind == 'gap' else name, it.title,
                                      it.code, src=it, src_index=k, src_save=save * 0x1000))
            save += it.save_units
        self.history = []           # (label, entries) before each change, for undo
        self.labels = []            # what was done, in order

    # --- state ---------------------------------------------------------------------------------------------
    def pending(self):
        return len(self.labels)

    def _push(self, label):
        self.history.append((label, copy.deepcopy(self.entries)))
        self.labels.append(label)

    def undo(self):
        """Undo the last change. Returns its label, or None."""
        if not self.history:
            return None
        label, self.entries = self.history.pop()
        self.labels.pop()
        return label

    def end(self):
        return self.loader.size + sum(e.size for e in self.entries)

    def units_used(self):
        return sum(e.units for e in self.entries)

    def offsets(self):
        """Where each entry will be on the cart."""
        out, off = [], self.loader.size
        for e in self.entries:
            out.append(off)
            off += e.size
        return out

    def _check(self, k):
        if not 0 <= k < len(self.entries):
            raise AddGameError(tr('Ese elemento ya no está en la lista.'))
        return self.entries[k]

    def _tidy(self):
        """Neighbouring gaps become one; gaps at the end are dropped (the list ends before them)."""
        out = []
        for e in self.entries:
            if e.is_gap and out and out[-1].is_gap:
                prev = out[-1]
                out[-1] = Entry('gap', prev.size + e.size, prev.units + e.units, GAP_NAME, GAP_TITLE.decode(),
                                GAP_CODE)
            else:
                out.append(e)
        while out and out[-1].is_gap:
            out.pop()
        self.entries = out

    # --- edits -------------------------------------------------------------------------------------------
    def add(self, game):
        """The game goes into the free gap where it fits best (space and save), or at the end. Returns its
        index."""
        size, need = len(game.image), game.image[0xBA]
        fits = [(e.size, k) for k, e in enumerate(self.entries) if e.is_gap and e.size >= size and e.units >= need]
        self._push(tr('añadir «{name}»', name=game.name))
        try:
            if fits:
                _, k = min(fits)
                self._into(k, game, keep_save=False)
                return k
            if self.end() + size > self.size:
                raise AddGameError(tr('No cabe: necesita {need} y quedan {free}.', need=f'{size / 2**20:.2f} MB',
                                      free=f'{max(0, self.size - self.end()) / 2**20:.2f} MB'))
            if self.units_used() + need > SRAM_UNITS:
                raise AddGameError(tr('No queda sitio para su partida: necesita {need} KB y quedan {free} KB de los '
                                      '252 KB para partidas de la tarjeta.', need=need * 4,
                                      free=max(0, SRAM_UNITS - self.units_used()) * 4))
            self.entries.append(self._new(game, need, 'empty'))
            return len(self.entries) - 1
        except AddGameError:
            self.undo()
            raise

    @staticmethod
    def _new(game, units, save):
        return Entry('new', len(game.image), units, game.name, game.title, game.code, game=game, save=save,
                     notes={'new'})

    def _into(self, k, game, keep_save):
        """Game in the place of entry k (a gap or a game being replaced); what is left stays a gap."""
        old = self.entries[k]
        size, need = len(game.image), game.image[0xBA]
        last = k == len(self.entries) - 1
        left = 0 if last else old.size - size
        units = need if left or last else old.units          # a full fit keeps all the save units
        save = 'empty'
        if keep_save:
            save = old.save if isinstance(old.save, bytes) else 'keep'
        e = self._new(game, units, save)
        if old.kind == 'cart':
            e.replaces = (old.src_index, old.name)
        elif old.kind == 'new':
            e.replaces = old.replaces
        if keep_save and old.kind == 'cart':
            e.src_save = old.src_save
        elif keep_save and old.kind == 'new' and old.save == 'keep':
            e.src_save = old.src_save
        self.entries[k] = e
        if left:
            self.entries.insert(k + 1, Entry('gap', left, old.units - units, GAP_NAME, GAP_TITLE.decode(),
                                             GAP_CODE))
        self._tidy()

    def remove(self, k):
        e = self._check(k)
        if e.is_gap:
            raise AddGameError(tr('Eso ya es un hueco libre.'))
        self._push(tr('quitar «{name}»', name=e.name))
        self.entries[k] = Entry('gap', e.size, e.units, GAP_NAME, GAP_TITLE.decode(), GAP_CODE)
        self._tidy()

    def move(self, i, j):
        """Entry i goes to position j (indices in the list as it is before the move). Returns where it ended
        up after tidying."""
        e = self._check(i)
        if not 0 <= j < len(self.entries) or i == j:
            return i
        if e.is_gap and j == len(self.entries) - 1:
            raise AddGameError(tr('Un hueco libre no puede quedar al final de la lista.'))
        self._push(tr('mover «{name}»', name=e.name))
        self.entries.insert(j, self.entries.pop(i))
        if not e.is_gap:
            e.notes.add('moved')
        self._tidy()
        return next((k for k, x in enumerate(self.entries) if x is e), min(j, len(self.entries) - 1))

    def rename(self, k, name):
        e = self._check(k)
        if e.is_gap:
            raise AddGameError(tr('Un hueco libre no tiene nombre propio.'))
        name = clean_name(name)
        if not name:
            raise AddGameError(tr('El nombre está vacío (solo valen letras sin acentos, números y signos básicos).'))
        if name == e.name:
            return
        self._push(tr('renombrar «{old}» a «{name}»', old=e.name, name=name))
        e.name = name
        e.notes.add('name')

    def replace(self, k, game, keep_save=False):
        """Entry k (a game) is replaced by a game of the same size or smaller."""
        e = self._check(k)
        if e.is_gap:
            raise AddGameError(tr('Solo se puede sustituir un juego.'))
        size, need = len(game.image), game.image[0xBA]
        if size > e.size:
            raise AddGameError(tr('«{name}» ocupa {need} y el sitio de «{old}» es de {have}: tiene que ser igual o '
                                  'más pequeño.', name=game.name, old=e.name, need=f'{size // 1024} KB',
                                  have=f'{e.size // 1024} KB'))
        last = k == len(self.entries) - 1
        if need > e.units and not last:
            raise AddGameError(tr('La partida de «{name}» necesita {need} KB y la de «{old}» tiene {have} KB.',
                                  name=game.name, old=e.name, need=need * 4, have=e.units * 4))
        if need > e.units and self.units_used() - e.units + need > SRAM_UNITS:
            raise AddGameError(tr('No queda sitio para su partida: necesita {need} KB y quedan {free} KB de los '
                                  '252 KB para partidas de la tarjeta.', need=need * 4,
                                  free=max(0, SRAM_UNITS - self.units_used() + e.units) * 4))
        self._push(tr('sustituir «{old}» por «{name}»', old=e.name, name=game.name))
        if last and need > e.units:
            e.units = need
        self._into(k, game, keep_save)

    def set_save(self, k, data):
        """The save of entry k becomes `data` (already the size of its save area)."""
        e = self._check(k)
        if e.is_gap or not e.units:
            raise AddGameError(tr('Este juego no tiene partida en la SRAM.'))
        if len(data) != e.units * 0x1000:
            raise AddGameError(tr('El archivo está vacío.') if not data else 'save size mismatch')
        self._push(tr('importar la partida de «{name}»', name=e.name))
        e.save = bytes(data)
        e.notes.add('save')

    def compact(self):
        """Close every gap: the games after them move up (with their saves) when saving."""
        if not any(e.is_gap for e in self.entries):
            raise AddGameError(tr('No hay huecos que compactar.'))
        self._push(tr('compactar'))
        for k, e in enumerate(self.entries):
            if not e.is_gap and any(x.is_gap for x in self.entries[:k]):
                e.notes.add('moved')
        self.entries = [e for e in self.entries if not e.is_gap]

    # --- what saving will do ------------------------------------------------------------------------------
    def summary(self):
        """The result of all the pending changes together, against the list read from the cart (not the steps
        that led to it): what is added, replaced, removed, moved, renamed, which saves are imported, how much
        has to be written and how much is left free."""
        offsets = self.offsets()
        kept = {e.src_index for e in self.entries if e.kind == 'cart'}
        replaced = [(e.replaces[1], e.name) for e in self.entries if e.kind == 'new' and e.replaces]
        gone_by_replace = {e.replaces[0] for e in self.entries if e.kind == 'new' and e.replaces}
        out = {
            'added': [e.name for e in self.entries if e.kind == 'new' and not e.replaces],
            'replaced': replaced,
            'removed': [self.base_names[k - 1] for k, it in enumerate(self.base[1:], 1)
                        if not is_gap(it) and k not in kept and k not in gone_by_replace],
            'moved': [(e.name, e.size) for e, off in zip(self.entries, offsets)
                      if e.kind == 'cart' and off != e.src.offset],
            'renamed': [(self.base_names[e.src_index - 1], e.name) for e in self.entries
                        if e.kind == 'cart' and e.name != self.base_names[e.src_index - 1]],
            'saves': [e.name for e in self.entries if e.kind != 'gap' and isinstance(e.save, bytes)],
            'gaps': sum(e.size for e in self.entries if e.is_gap),
            'free_end': self.size - self.end(),
        }
        out['write'] = (sum(e.size for e in self.entries if e.kind == 'new')
                        + sum(size for _, size in out['moved']))
        return out
