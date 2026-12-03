"""The "Añadir juegos" window: one or several ROMs (picked or dropped), each with its menu name and an optional
IPS/UPS/BPS patch, and where each will go on the cart before anything is written."""
import dataclasses
import pathlib
import re

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView, QDialog, QFileDialog, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMessageBox, QPushButton,
    QTableWidget, QTableWidgetItem, QVBoxLayout,
)

from . import addgame, gamedb, rompatch, theme
from .addgame import AddGameError
from .i18n import tr

ROM_EXT = ('.gba', '.agb', '.bin')
PATCH_EXT = ('.ips', '.ups', '.bps')
CART_BYTES = 32 * 1024 * 1024


def human(n):
    return f'{n / 1048576:.2f} MB' if n >= 1048576 else f'{n / 1024:.0f} KB'


class Candidate:
    def __init__(self, path, db):
        self.path = pathlib.Path(path)
        self.patch = None
        self.db = db
        self.rom = self.path.read_bytes()
        self.name = None
        self.error = None
        self.game = None
        self.entry = None
        self.refresh()

    def refresh(self):
        """Patch (if any) and prepare; errors stay in self.error."""
        self.error = None
        try:
            rom = self.rom
            if self.patch:
                rom = rompatch.apply(rom, self.patch.read_bytes())
            game = addgame.prepare(rom, self.name or '')
        except (OSError, AddGameError) as e:
            self.game, self.error = None, str(e)
            return
        self.game = game
        self.entry = self.db and (self.db.by_rom(rom) or (None if self.patch else self.db.by_code(game.code)))
        if self.name is None:           # the first time: a readable default ("Super Mario Advance")
            self.name = (gamedb.short_name(self.entry['name']) if self.entry
                         else game.title.title() if game.title else self.path.stem)[:30]

    def prepared(self):
        """The game as prepared in the list (patch and save adaptation already done) with the final menu name:
        the name is not in the image, so nothing is prepared again."""
        clean = re.sub(r'[^ -~]', '', self.name or '').strip()[:30] or self.game.title
        return dataclasses.replace(self.game, name=clean)


def plan_places(items, games, cart_bytes=CART_BYTES):
    """Where each game would go, as the add job will place them one after the other: the smallest free gap
    that holds it and its save, else the end of the list. -> [(text, ok)]"""
    holes = [[it.size, it.save_units, it.offset] for it in items[1:] if it.is_gap]
    end_free = cart_bytes - (items[-1].offset + items[-1].size) if items else 0
    used = sum(it.save_units for it in items[1:])
    out = []
    for g in games:
        size, units = len(g.image), g.image[0xBA]
        fits = [h for h in holes if h[0] >= size and h[1] >= units]
        if fits:
            h = min(fits, key=lambda h: h[0])
            out.append((tr('hueco en {offset}', offset=f'0x{h[2]:07X}'), True))
            h[0] -= size                # what is left of it stays a gap
            h[2] += size
            h[1] = 0
            continue
        if end_free < size:
            out.append((tr('no cabe (quedan {free})', free=human(max(end_free, 0))), False))
            continue
        if used + units > addgame.SRAM_UNITS:
            out.append((tr('no cabe su partida: necesita {need} KB, quedan {free} KB',
                           need=units * 4, free=max(0, addgame.SRAM_UNITS - used) * 4), False))
            continue
        end_free -= size
        used += units
        out.append((tr('al final'), True))
    return out


class AddDialog(QDialog):
    COLS = 7      # Juego, Código, Tamaño, Partida, Nombre en el menú, Parche, Dónde

    def __init__(self, parent, files, items, db, start_dir, cart_bytes=CART_BYTES):
        super().__init__(parent)
        self.items, self.db, self.start_dir, self.cart_bytes = items, db, start_dir, cart_bytes
        self.rows = []
        self.setWindowTitle(tr('Añadir juegos'))
        self.resize(1060, 420)
        self.setAcceptDrops(True)
        v = QVBoxLayout(self)
        v.addWidget(QLabel(tr('Revisa los nombres del menú (letras sin acentos, máx. 30). Puedes arrastrar más ROMs '
                              'aquí.'), objectName='muted'))
        self.table = QTableWidget(0, self.COLS)
        self.table.setHorizontalHeaderLabels([tr('Juego'), tr('Código'), tr('Tamaño'), tr('Partida'),
                                              tr('Nombre en el menú'), tr('Parche'), tr('Dónde')])
        self.table.verticalHeader().hide()
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setShowGrid(False)
        h = self.table.horizontalHeader()
        for i in range(self.COLS):
            h.setSectionResizeMode(i, QHeaderView.ResizeToContents)
        h.setSectionResizeMode(0, QHeaderView.Stretch)     # the game's name takes what is left
        for col, width in ((4, 230), (5, 170)):
            h.setSectionResizeMode(col, QHeaderView.Fixed)
            h.resizeSection(col, width)
        self.table.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.table.setTextElideMode(Qt.ElideMiddle)
        v.addWidget(self.table, 1)
        self.summary = QLabel(objectName='muted')
        self.summary.setWordWrap(True)
        v.addWidget(self.summary)
        row = QHBoxLayout()
        row.addWidget(QPushButton(tr('Añadir archivos…'), clicked=self.pick_files))
        self.remove_btn = QPushButton(tr('Quitar de la lista'), clicked=self.remove_selected)
        row.addWidget(self.remove_btn)
        row.addStretch(1)
        row.addWidget(QPushButton(tr('Cancelar'), clicked=self.reject))
        self.ok = QPushButton(objectName='primary', clicked=self.accept)
        row.addWidget(self.ok)
        v.addLayout(row)
        self.add_files(files)

    # --- files -----------------------------------------------------------------------------------
    def add_files(self, files):
        bad = []
        for f in files:
            p = pathlib.Path(f)
            if p.suffix.lower() in PATCH_EXT:
                bad.append(tr('{name}: es un parche; añade la ROM y elige el parche en su fila.', name=p.name))
                continue
            try:
                self.rows.append(Candidate(p, self.db))
            except OSError as e:
                bad.append(f'{p.name}: {e}')
        if bad:
            QMessageBox.warning(self, tr('Añadir juegos'), '\n'.join(bad))
        self.fill()

    def pick_files(self):
        files, _ = QFileDialog.getOpenFileNames(self, tr('Juegos de GBA para añadir'), self.start_dir,
                                                tr('ROM de GBA') + ' (*.gba *.agb *.bin);;' + tr('Todos los archivos')
                                                + ' (*)')
        if files:
            self.start_dir = str(pathlib.Path(files[0]).parent)
            self.add_files(files)

    def remove_selected(self):
        for r in sorted({i.row() for i in self.table.selectionModel().selectedRows()}, reverse=True):
            del self.rows[r]
        self.fill()

    def choose_patch(self, cand):
        if cand.patch:
            cand.patch = None
        else:
            path, _ = QFileDialog.getOpenFileName(self, tr('Parche para {name}', name=cand.path.name),
                                                  str(cand.path.parent),
                                                  tr('Parche') + ' (*.ips *.ups *.bps);;' + tr('Todos los archivos') + ' (*)')
            if not path:
                return
            cand.patch = pathlib.Path(path)
            cand.name = None            # the patched game may be another one (a translation keeps its name)
        cand.refresh()
        self.fill()

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        self.add_files([u.toLocalFile() for u in e.mimeData().urls() if u.isLocalFile()])

    # --- table -----------------------------------------------------------------------------------
    def fill(self):
        self.table.setRowCount(0)       # drops the old name boxes and patch buttons
        self.table.setRowCount(len(self.rows))
        ready = [c.game for c in self.rows if c.game]
        places = iter(plan_places(self.items, ready, self.cart_bytes))
        self.all_ok = bool(self.rows)
        for r, c in enumerate(self.rows):
            g = c.game
            place, ok = next(places) if g else (c.error or '?', False)
            self.all_ok &= ok
            game = c.entry['name'] if c.entry else (g.title if g else '')
            save = (tr(g.save) + (' → SRAM' if g.patched else '')) if g else ''
            cells = [game or c.path.name, g.code if g else '', human(len(g.image)) if g else '', save, None, None, place]
            for col, text in enumerate(cells):
                if text is None:
                    continue
                item = QTableWidgetItem(text)
                item.setToolTip(str(c.path) if col == 0 else text)
                if col == 6 and not ok:
                    item.setForeground(QColor(theme.c('error')))
                if col == 0 and c.patch and rompatch.kind(c.patch.read_bytes()) == 'IPS':
                    item.setToolTip(tr('Los parches IPS no dicen para qué ROM son: comprueba que es la versión '
                                       'correcta del juego.'))
                self.table.setItem(r, col, item)
            edit = QLineEdit(c.name or '')
            edit.setMaxLength(30)
            edit.setEnabled(g is not None)
            edit.textEdited.connect(lambda text, c=c: setattr(c, 'name', text))
            self.table.setCellWidget(r, 4, edit)
            label = c.patch.name if c.patch else tr('Ninguno…')
            if len(label) > 20:
                label = label[:9] + '…' + label[-9:]
            btn = QPushButton(('✕ ' + label) if c.patch else label, clicked=lambda _=False, c=c: self.choose_patch(c))
            btn.setToolTip(tr('Quitar el parche {name}', name=c.patch.name) if c.patch
                           else tr('Aplicar un parche IPS, UPS o BPS a esta ROM'))
            self.table.setCellWidget(r, 5, btn)
        n = len(self.rows)
        self.ok.setText(tr('Grabar {n} juego(s)', n=n))
        self.ok.setEnabled(self.all_ok)
        total = sum(len(c.game.image) for c in self.rows if c.game)
        text = tr('{n} juego(s), {size} en total.', n=n, size=human(total))
        if any(c.patch and rompatch.kind(c.patch.read_bytes()) == 'IPS' for c in self.rows):
            text += ' ' + tr('Los parches IPS no dicen para qué ROM son: comprueba que es la versión correcta.')
        if not self.all_ok and self.rows:
            text += ' ' + tr('Algún juego no cabe o no se puede preparar: quítalo de la lista (o usa «Compactar»).')
        text += ' ' + tr('Antes de cada uno se guarda una instantánea de lo que se toca.')
        self.summary.setText(text)

    def games(self):
        """The prepared games with their final names (call after accept)."""
        return [c.prepared() for c in self.rows if c.game]
