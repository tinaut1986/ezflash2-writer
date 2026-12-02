"""Side panel with what libretro knows about the selected game (gamedb.py): box art, full name, region,
languages, genre, developer, publisher, year, players, title screen and an in-game picture.

The database and the pictures are fetched on background threads; the panel never waits for the network."""
import threading

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (QApplication, QDialog, QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea,
                               QSizePolicy, QVBoxLayout, QWidget)

from . import gamedb, theme
from .i18n import tr


class GameInfo(QObject):
    """The loaded GameDB (or None) and picture downloads; signals arrive in the GUI thread."""
    loaded = Signal(object)            # GameDB or an error message (str)
    picture = Signal(str, str, object)  # name, kind, path or None

    def __init__(self, parent=None):
        super().__init__(parent)
        self.db = None
        self.error = None
        self.loading = False
        self.loaded.connect(self._loaded)

    def load(self, refresh=False):
        if self.loading:
            return
        self.loading = True

        def go():
            try:
                self.loaded.emit(gamedb.GameDB.load(refresh))
            except Exception as e:  # noqa: BLE001
                self.loaded.emit(str(e).splitlines()[0] if str(e) else type(e).__name__)
        threading.Thread(target=go, daemon=True).start()

    def _loaded(self, result):
        self.loading = False
        if isinstance(result, gamedb.GameDB):
            self.db, self.error = result, None
        else:
            self.error = result

    def fetch(self, name, kinds=gamedb.KINDS):
        def go():
            for kind in kinds:
                try:
                    path = gamedb.thumbnail(name, kind)
                except Exception:  # noqa: BLE001  (no network: the panel just shows no picture)
                    path = None
                self.picture.emit(name, kind, path)
        threading.Thread(target=go, daemon=True).start()


class PictureLabel(QLabel):
    """A picture in the panel: a click shows it large."""
    full = None                          # (QPixmap, game name)

    def setPixmap(self, pm):
        super().setPixmap(pm)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip(tr('Clic para verla más grande'))

    def clear(self):
        super().clear()
        self.unsetCursor()
        self.setToolTip('')

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.LeftButton and self.full:
            PictureViewer(self.window(), *self.full).exec()


class PictureViewer(QDialog):
    """One picture as large as fits on the screen (small ones are scaled up without smoothing, like pixels);
    a click or Esc closes it."""

    def __init__(self, parent, pm, name):
        super().__init__(parent)
        self.setWindowTitle(name)
        screen = (parent.screen() if parent else QApplication.primaryScreen()).availableGeometry()
        max_w, max_h = int(screen.width() * 0.85), int(screen.height() * 0.85)
        scale = min(max_w / pm.width(), max_h / pm.height())
        pixel_art = pm.width() <= 320 and pm.height() <= 240     # a GBA screen (240x160): whole steps, sharp
        if pixel_art and scale > 1:
            scale = max(1, int(scale))
        mode = Qt.FastTransformation if pixel_art else Qt.SmoothTransformation
        shown = pm.scaled(int(pm.width() * scale), int(pm.height() * scale), Qt.KeepAspectRatio, mode)
        v = QVBoxLayout(self)
        v.setContentsMargins(8, 8, 8, 8)
        pic = QLabel(alignment=Qt.AlignCenter)
        pic.setPixmap(shown)
        pic.setCursor(Qt.PointingHandCursor)
        pic.mouseReleaseEvent = lambda e: self.accept()
        v.addWidget(pic)
        self.adjustSize()


class InfoPanel(QFrame):
    enable_requested = Signal()

    BOX_W = 230
    BOX_H = 190         # box art is scaled to fit this, whatever its shape

    def __init__(self, info: GameInfo):
        super().__init__(objectName='infopanel')
        self.info = info
        self.entry = None
        self.setMinimumWidth(self.BOX_W + 24)
        self.setMaximumWidth(self.BOX_W + 80)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea(widgetResizable=True, frameShape=QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setStyleSheet('QScrollArea, QScrollArea > QWidget > QWidget { background: transparent; }')
        body = QWidget()
        scroll.setWidget(body)
        outer.addWidget(scroll)
        v = QVBoxLayout(body)
        v.setContentsMargins(12, 12, 12, 12)
        v.setSpacing(8)
        self.box = PictureLabel(alignment=Qt.AlignCenter)
        self.box.setMinimumHeight(120)
        self.name = QLabel(objectName='title')
        self.name.setWordWrap(True)
        self.facts = QLabel(objectName='muted')
        self.facts.setWordWrap(True)
        self.facts.setTextFormat(Qt.RichText)
        shots = QHBoxLayout()
        shots.setSpacing(6)
        self.title_shot = PictureLabel(alignment=Qt.AlignCenter)
        self.snap = PictureLabel(alignment=Qt.AlignCenter)
        shots.addWidget(self.title_shot)
        shots.addWidget(self.snap)
        self.note = QLabel(objectName='muted')
        self.note.setWordWrap(True)
        # a lambda: clicked(bool) passed straight to the argument-less signal is dropped by Qt
        self.enable = QPushButton(tr('Mostrar carátulas'), objectName='primary',
                                  clicked=lambda: self.enable_requested.emit())
        for w in (self.box, self.name, self.facts):
            v.addWidget(w)
        v.addLayout(shots)
        v.addWidget(self.note)
        v.addWidget(self.enable, 0, Qt.AlignLeft)
        v.addStretch(1)
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Expanding)
        info.picture.connect(self._picture)
        self.show_off()

    # --- states --------------------------------------------------------------------------------
    def _clear(self):
        for w in (self.box, self.title_shot, self.snap):
            w.clear()
            w.full = None
            w.setStyleSheet('')
            w.setVisible(False)         # shown again when its picture arrives
        self.box.setVisible(False)
        self.name.setText('')
        self.facts.setText('')
        self.note.setText('')
        self.enable.setVisible(False)

    def show_off(self):
        self._clear()
        self.entry = None
        self.name.setText(tr('Carátulas e información'))
        self.note.setText(tr('Muestra la carátula, el nombre completo, la región y otros datos del juego '
                             'seleccionado, de las bases de datos públicas de libretro (se descargan de GitHub '
                             'y se guardan en tu PC).'))
        self.enable.setVisible(True)

    def show_message(self, text):
        self._clear()
        self.entry = None
        self.note.setText(text)

    def show_game(self, entry, details, verified=None):
        """entry: a gamedb entry; verified: None (not checked), True / False for a dumped ROM."""
        same = self.entry is not None and self.entry['name'] == entry['name']
        self.entry = entry
        if not same:
            self._clear()
            self.box.setVisible(True)
            self.box.setText(tr('Cargando la carátula…'))
            self.info.fetch(entry['name'])
        self.name.setText(entry['name'].split(' (')[0])
        rows = []

        def add(label, value):
            if value:
                rows.append(f'<b>{label}</b>: {_esc(value)}')
        add(tr('Región'), entry['region'].replace(' / ', ', '))
        add(tr('Idiomas'), entry['language'].replace(' / ', ', '))
        add(tr('Género'), details.get('genre'))
        add(tr('Desarrolladora'), details.get('developer'))
        if details.get('publisher') and details.get('publisher') != details.get('developer'):
            add(tr('Editora'), details.get('publisher'))
        add(tr('Año'), details.get('releaseyear'))
        add(tr('Jugadores'), details.get('maxusers'))
        add(tr('Código'), entry['serial'])
        self.facts.setText('<br>'.join(rows))
        if verified is True:
            self.note.setText('✔ ' + tr('Volcado verificado: coincide con No-Intro.'))
        elif verified is False:
            self.note.setText(tr('El volcado no coincide con ninguna ROM conocida de No-Intro: puede ser una '
                                 'versión sin catalogar o haberse leído con errores.'))
        else:
            self.note.setText('')

    def _picture(self, name, kind, path):
        if not self.entry or self.entry['name'] != name:
            return
        target = {'Named_Boxarts': self.box, 'Named_Titles': self.title_shot, 'Named_Snaps': self.snap}[kind]
        if not path:
            if kind == 'Named_Boxarts':
                target.setText(tr('Sin carátula'))
                target.setVisible(True)
            return
        target.setVisible(True)
        pm = QPixmap(str(path))
        if pm.isNull():
            target.clear()
            target.setVisible(False)
            return
        target.full = (pm, self.entry['name'])  # the picture at its own size, for the click
        if kind == 'Named_Boxarts':
            pm = pm.scaled(self.BOX_W, self.BOX_H, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        else:
            pm = pm.scaledToWidth((self.BOX_W - 6) // 2, Qt.SmoothTransformation)
        target.setPixmap(pm)
        target.setStyleSheet('' if kind == 'Named_Boxarts' else f'border: 1px solid {theme.c("border")};')


def _esc(text):
    import html
    return html.escape(str(text))


__all__ = ['GameInfo', 'InfoPanel']
