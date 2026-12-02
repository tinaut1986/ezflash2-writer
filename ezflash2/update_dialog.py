"""Update checks in the background and the window that shows them (the network part is updater.py)."""
import threading
import time

from PySide6.QtCore import QObject, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QApplication, QDialog, QHBoxLayout, QLabel, QProgressBar, QPushButton, QTextBrowser, QVBoxLayout,
)

from . import updater
from .i18n import tr

CHECK_EVERY_MS = 6 * 3600 * 1000


class Updater(QObject):
    """phase: idle | checking | none | disabled | error | downloading | manual | ready | installing"""
    changed = Signal()
    _done = Signal(object)          # results of the background thread, handled in the GUI thread

    def __init__(self, parent, lang, betas, can_install_now):
        super().__init__(parent)
        self.lang, self.betas = lang, betas
        self.can_install_now = can_install_now      # () -> True when no cart job is running
        self.state = {'phase': 'idle', 'release': None, 'notes': [], 'progress': (0, 0), 'error': None,
                      'path': None}
        self.dialog = None
        self.shown_for = None
        self.by_user = False
        self.busy = False
        self._done.connect(self._finish)
        self.timer = QTimer(self, interval=CHECK_EVERY_MS, timeout=lambda: self.check(False))

    # --- control -------------------------------------------------------------------------------
    def start_background(self, enabled):
        if enabled and updater.frozen():
            QTimer.singleShot(10000, lambda: self.check(False))
            self.timer.start()
        else:
            self.timer.stop()

    def set_betas(self, betas):
        self.betas = betas
        self.shown_for = None

    def check(self, by_user):
        if by_user and self.state['phase'] in ('downloading', 'manual', 'ready'):
            return self.show()
        if self.busy:
            return
        if not updater.frozen():
            self._set(phase='disabled')
            return self.show() if by_user else None
        self.by_user = by_user
        self._set(phase='checking', error=None)
        if by_user:
            self.show()
        self._run(self._check_work)

    # --- background work -------------------------------------------------------------------------
    def _run(self, work):
        self.busy = True

        def go():
            try:
                result = work()
            except Exception as e:  # noqa: BLE001
                result = ('error', str(e).splitlines()[0] if str(e) else type(e).__name__)
            self._done.emit(result)
        threading.Thread(target=go, daemon=True).start()

    def _check_work(self):
        found = updater.newer(updater.releases(), updater.current_version(), self.betas)
        if not found:
            return ('none',)
        rel = found[0]
        lines, _ = updater.notes(rel, self.lang)
        if not updater.can_install() or not rel['asset']:
            return ('manual', rel, lines)
        name, url, size = rel['asset']
        self._done.emit(('downloading', rel, lines))
        last = [0.0]

        def progress(done, total):
            if time.monotonic() - last[0] > 0.2:
                last[0] = time.monotonic()
                self._done.emit(('progress', done, total))
        path = updater.download(url, size, progress)
        return ('ready', rel, lines, path)

    def _finish(self, result):
        kind = result[0]
        if kind == 'progress':
            self._set(progress=(result[1], result[2]))
            return
        if kind == 'downloading':
            self._set(phase='downloading', release=result[1], notes=result[2], progress=(0, 0))
            self._announce(result[1], 'download')
            return
        self.busy = False
        if kind == 'none':
            self._set(phase='none')
        elif kind == 'error':
            # no network in the background: quiet, it is tried again later
            if self.by_user or self.state['phase'] == 'downloading':
                self._set(phase='error', error=result[1])
                self.show()
            else:
                self._set(phase='idle')
        elif kind == 'manual':
            self._set(phase='manual', release=result[1], notes=result[2])
            self._announce(result[1], 'manual')
        elif kind == 'ready':
            self._set(phase='ready', release=result[1], notes=result[2], path=result[3])
            self._announce(result[1], 'ready')
        self.by_user = False

    def _announce(self, rel, what):
        key = (rel['tag'], what)
        if self.by_user or self.shown_for != key:
            self.shown_for = key
            self.show()

    def _set(self, **kw):
        self.state.update(kw)
        self.changed.emit()

    # --- the window ------------------------------------------------------------------------------
    def show(self):
        # on top of whatever modal window is open (Ajustes, when "Buscar ahora" is clicked there); a window
        # owned by the main window would open behind it
        owner = QApplication.activeModalWidget() or self.parent()
        if self.dialog is not None and self.dialog.parent() is not owner:
            self.dialog.deleteLater()
            self.dialog = None
        if self.dialog is None:
            self.dialog = UpdateDialog(owner, self)
            self.dialog.destroyed.connect(self._dialog_gone)    # with its owner (Ajustes closed)
        self.dialog.refresh()
        self.dialog.show()
        self.dialog.raise_()
        self.dialog.activateWindow()

    def _dialog_gone(self, *_):
        self.dialog = None

    def install(self):
        if self.state['phase'] != 'ready':
            return
        if not self.can_install_now():
            self._set(error=tr('Espera a que termine la operación con la tarjeta.'))
            return
        self._set(phase='installing')
        try:
            updater.install(self.state['path'])
        except OSError as e:
            self._set(phase='error', error=str(e))
            return
        QTimer.singleShot(800, self.parent().close)


def _version(rel):
    return '.'.join(map(str, rel['version'])) if rel else ''


class UpdateDialog(QDialog):
    def __init__(self, parent, upd):
        super().__init__(parent)
        self.upd = upd
        self.setWindowTitle(tr('Actualización de EZ-Flash II Writer'))
        self.resize(520, 420)
        v = QVBoxLayout(self)
        self.title = QLabel(objectName='title')
        self.detail = QLabel(objectName='muted')
        self.detail.setWordWrap(True)
        self.notes = QTextBrowser()
        self.notes.setOpenExternalLinks(True)
        self.bar = QProgressBar(maximum=1000, textVisible=True)
        v.addWidget(self.title)
        v.addWidget(self.detail)
        v.addWidget(self.notes, 1)
        v.addWidget(self.bar)
        row = QHBoxLayout()
        row.addStretch(1)
        self.later = QPushButton(tr('Más tarde'), clicked=self.hide)
        self.retry = QPushButton(tr('Reintentar'), clicked=lambda: upd.check(True))
        self.page = QPushButton(tr('Abrir la página de la versión'), clicked=self.open_page)
        self.go = QPushButton(tr('Reiniciar e instalar'), objectName='primary', clicked=upd.install)
        for b in (self.later, self.retry, self.page, self.go):
            row.addWidget(b)
        v.addLayout(row)
        upd.changed.connect(self.refresh)

    def open_page(self):
        rel = self.upd.state['release']
        QDesktopServices.openUrl(QUrl(rel['page'] if rel else updater.PAGE))

    def refresh(self):
        s = self.upd.state
        phase, rel = s['phase'], s['release']
        ver = _version(rel) + (' (beta)' if rel and rel['beta'] else '')
        title, detail = {
            'idle': (tr('Actualizaciones'), ''),
            'checking': (tr('Buscando actualizaciones…'), ''),
            'none': (tr('Tienes la última versión'), tr('Versión instalada: {v}', v=updater.__version__)),
            'disabled': (tr('Actualizaciones'), tr('Solo la app instalada se actualiza sola; ejecutada desde el '
                                                   'código fuente, actualízala con git.')),
            'error': (tr('No se ha podido comprobar'), s['error'] or ''),
            'downloading': (tr('Nueva versión {v}', v=ver), tr('Descargando…')),
            'manual': (tr('Nueva versión {v}', v=ver), tr('Descárgala desde su página e instálala.')),
            'ready': (tr('Nueva versión {v}', v=ver), tr('Descargada. Al reiniciar se instala y la app se vuelve a '
                                                         'abrir sola.')),
            'installing': (tr('Instalando {v}…', v=ver), tr('La app se cierra y se vuelve a abrir sola.')),
        }[phase]
        if phase == 'ready' and s['error']:
            detail = s['error']
        self.title.setText(title)
        self.detail.setText(detail)
        lines = s['notes'] if phase in ('downloading', 'manual', 'ready', 'installing') else []
        self.notes.setVisible(bool(lines))
        self.notes.setHtml('<ul>' + ''.join(f'<li>{_esc(x)}</li>' for x in lines) + '</ul>' if lines else '')
        done, total = s['progress']
        self.bar.setVisible(phase == 'downloading')
        self.bar.setValue(int(done * 1000 / total) if total else 0)
        self.bar.setFormat(f'{done / 1048576:.1f} / {total / 1048576:.1f} MB' if total else '')
        self.retry.setVisible(phase == 'error')
        self.page.setVisible(phase in ('manual', 'ready', 'downloading') and rel is not None)
        self.go.setVisible(phase == 'ready')
        self.later.setVisible(phase != 'installing')
        self.later.setText(tr('Cerrar') if phase in ('none', 'disabled', 'error', 'checking', 'idle') else tr('Más tarde'))
        self.adjustSize() if not lines else None


def _esc(text):
    import html
    return html.escape(text)
