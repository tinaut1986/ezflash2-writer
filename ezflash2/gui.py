"""EZ-Flash II Writer: desktop app (PySide6).

All USB work runs in one worker thread; the UI polls the writer state while idle.
"""
import datetime
import errno
import html
import os
import pathlib
import sys
import time
import traceback
from collections import deque

import usb.core
import usb.util

from PySide6.QtCore import Qt, QObject, QThread, Signal, Slot, QTimer, QUrl
from PySide6.QtCore import QEvent, QRectF
from PySide6.QtGui import (QAction, QColor, QDesktopServices, QFont, QIcon, QKeySequence, QPainter, QPainterPath,
                           QDrag, QPalette, QPixmap, QShortcut)
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QFileDialog, QFrame, QHBoxLayout, QHeaderView, QLabel, QMainWindow, QMenu,
    QInputDialog, QMessageBox, QSizePolicy, QPlainTextEdit, QProgressBar, QPushButton, QSplitter, QTableWidget, QTableWidgetItem,
    QToolTip, QVBoxLayout, QWidget,
)

from . import __version__, contacts, firmware, usbdev
from .i18n import tr
from . import edit, logfile
from .addgame import SRAM_UNITS, AddGameError
from .backup import BackupError, backup, export_items
from .flash import FlashError
from . import settings_dialog
from .settings_dialog import SettingsDialog
from .cart import EZCart, MIB, Item, size_name
from . import support
from . import draft as drafts, gamedb, gaps, journal, original, own_loader, saves, theme, winusb_driver
from . import save as cartsave
from .info_panel import GameInfo, InfoPanel
from . import paths
from .paths import documents_dir, downloads_dir

CART_BYTES = 32 * MIB  # 256 Mbit EZ-Flash II; a bigger cart's size comes with the scan (cart.count_pages)


def _loader_past_32():
    return tr('La lista de esta tarjeta pasa de los primeros 32 MB y el cargador propio todavía no ve más allá: '
              'se deja el cargador que tiene.')
# jobs that write to an EZ-Flash II: each is noted in journal.py while it runs (MainWindow.write_label)
WRITE_JOBS = ('save', 'loader', 'restore', 'restore_backup')

STATE_TEXT = {
    'absent': ('Grabador no conectado', 'Conecta el grabador EZ-Writer por USB.', '#7a7f87'),
    'cold': ('Grabador sin firmware', 'Cargando el firmware…', '#d9a441'),
    'cold-nofirmware': ('Falta el firmware', 'Indica el ZIP de EZClient o el archivo ezwinit.sys (solo una vez).',
                        '#d9a441'),
    'cold-nodriver': ('Sin driver USB', 'Falta el driver WinUSB del grabador (dispositivo 0547:2131).', '#d9534f'),
    'warm-nodriver': ('Sin driver USB', 'Falta el driver WinUSB del grabador con el firmware cargado (dispositivo '
                      '0548:1005).', '#d9534f'),
    'warm': ('Grabador listo', '', '#3fb950'),
    # a job or the background check failed: shown until the writer answers again
    'stuck': ('El grabador no responde', 'Desenchúfalo, espera unos segundos y vuelve a enchufarlo.', '#d9534f'),
    'busy': ('El grabador está ocupado', 'Lo está usando otro programa (¿otra ventana de esta app?).', '#d9a441'),
    'denied': ('Sin permiso para usar el grabador', 'Falta dar permiso a tu usuario en Linux: las instrucciones están '
               'en el registro.', '#d9534f'),
}


# what gives a Linux user access to the writer (packaging/linux/60-ezflash2-writer.rules), for a terminal
UDEV_COMMANDS = (
    'sudo curl -fLo /etc/udev/rules.d/60-ezflash2-writer.rules https://raw.githubusercontent.com/tinaut1986/'
    'ezflash2-writer/main/packaging/linux/60-ezflash2-writer.rules\n'
    'sudo udevadm control --reload\n'
    'sudo udevadm trigger')


def usb_error_kind(e, platform=sys.platform):
    """'denied' (Linux: the user may not open the device), 'busy' (someone else has it) or 'usb'."""
    code = getattr(e, 'errno', None)
    if code == errno.EACCES or 'Access denied' in str(e):
        # Windows answers this when another program has the writer open; Linux when the udev rule is missing
        return 'denied' if platform.startswith('linux') else 'busy'
    return 'busy' if code == errno.EBUSY else 'usb'


def human(n):
    return f'{n / MIB:.2f} MB' if n >= MIB else f'{n / 1024:.0f} KB'


def item_color(index):
    """Colour of list item `index` in the current theme (theme.py): the loader is neutral, games take the
    categorical slots in order, and games past the 8th fold into one neutral (never a cycled hue)."""
    if index == 0:
        return theme.c('loader')
    series = theme.series()
    return series[index - 1] if index - 1 < len(series) else theme.c('other')


def human_amount(done, total):
    """'12.30 MB de 32.00 MB' for byte counts, '3 de 152' for small counts (blocks, items)."""
    if total >= 64 * 1024:
        return tr('{done} de {total}', done=human(done), total=human(total))
    return tr('{done} de {total}', done=done, total=total)


class UsageBar(QWidget):
    """Thin segmented bar: one segment per list item over the cart size, free space as the track.
    Hover shows the part's name, size and share; the table's colour dots are its legend. The parts of the
    selected rows are drawn full and outlined, the others faded; a click selects the part's row."""
    HEIGHT = 10
    PAD = 3                  # room above and below for the selection outline
    GAP = 2
    FADED = 0.35             # opacity of the parts that are not selected, while something is selected
    part_clicked = Signal(int)      # list index, or -1 for the free space at the end

    def __init__(self, total, height=None):
        super().__init__()
        if height:
            self.HEIGHT = height
        self.total = total
        self.parts = []          # (name, size, color)
        self.selected = set()
        self.setMinimumHeight(self.HEIGHT + 2 * self.PAD + 2)
        self.setMouseTracking(True)

    def set_selected(self, indices):
        self.selected = set(indices)
        self.update()

    def set_parts(self, parts):
        """parts in cart order; a part with colour None is a free gap (drawn as empty track)."""
        self.parts = parts
        used = sum(s for _, s, c in parts if c)
        free = self.total - used
        self.setAccessibleName(tr('Ocupación: {parts}, libre {free}',
                                  parts=', '.join(f'{n} {human(s)}' for n, s, _ in parts), free=human(free)))
        self.update()

    MIN_PART = 6    # px: every part stays visible; exact sizes are in the tooltip and the table

    def _rects(self):
        w = self.width()
        widths = [size * w / self.total for _, size, _ in self.parts]
        small = [i for i, pw in enumerate(widths) if 0 < pw < self.MIN_PART]
        if small:
            extra = sum(self.MIN_PART - widths[i] for i in small)
            big = sum(pw for i, pw in enumerate(widths) if i not in small)
            scale = (big - extra) / big if big > extra else 1.0
            widths = [self.MIN_PART if i in small else pw * scale for i, pw in enumerate(widths)]
        x = 0.0
        out = []
        for (name, size, color), pw in zip(self.parts, widths):
            out.append((x, pw, name, size, color))
            x += pw
        return out

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        y = (self.height() - self.HEIGHT) / 2
        rects = self._rects()
        p.save()
        clip = QPainterPath()
        clip.addRoundedRect(QRectF(0, y, self.width(), self.HEIGHT), self.HEIGHT / 2, self.HEIGHT / 2)
        p.setClipPath(clip)
        p.fillRect(QRectF(0, y, self.width(), self.HEIGHT), QColor(theme.c('track')))
        surface = QColor(theme.c('card'))
        dim = bool(self.selected & set(range(len(rects))))
        for k, (x, pw, _, _, color) in enumerate(rects):
            if color is None:
                continue                # free gap: the track shows through
            c = QColor(color)
            if dim and k not in self.selected:
                c.setAlphaF(self.FADED)
            p.fillRect(QRectF(x, y, pw, self.HEIGHT), c)
            p.fillRect(QRectF(x + pw - self.GAP / 2, y, self.GAP, self.HEIGHT), surface)   # 2px surface gap
        p.restore()
        # outline of each selected part (gaps too), drawn outside the clip so it reaches past the bar
        pen = QColor(theme.c('text'))
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        for k, (x, pw, _, _, _) in enumerate(rects):
            if k in self.selected and pw > 0:
                r = QRectF(x + 0.5, y - self.PAD + 1.5, max(pw - self.GAP, 2), self.HEIGHT + 2 * self.PAD - 3)
                p.drawRoundedRect(r, 3, 3)
        p.end()

    def _index_at(self, x):
        for k, (rx, pw, _, _, _) in enumerate(self._rects()):
            if pw > 0 and rx <= x < rx + pw:
                return k
        return -1

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self.part_clicked.emit(self._index_at(e.position().x()))

    def mouseMoveEvent(self, e):
        x = e.position().x()
        self.setCursor(Qt.PointingHandCursor if self._index_at(x) >= 0 else Qt.ArrowCursor)
        for rx, pw, name, size, color in self._rects():
            if pw > 0 and rx <= x < rx + pw:
                label = tr('Hueco libre') if color is None else name
                QToolTip.showText(e.globalPosition().toPoint(),
                                  f'{label}\n{human(size)} · {size * 100 / self.total:.1f} %', self)
                return
        used = sum(s for _, s, _ in self.parts)
        QToolTip.showText(e.globalPosition().toPoint(),
                          tr('Libre') + f'\n{human(self.total - used)} · {(self.total - used) * 100 / self.total:.1f} %',
                          self)


class ListTable(QTableWidget):
    """The cart's list. Its own surface and border (theme.py) set it apart from the card, and when it is empty
    it says why, instead of being a blank area under its header."""
    placeholder = ''
    rename_requested = Signal()
    row_dropped = Signal(int, int)      # a row dragged from row a to the place before row b (b = rowCount: last)
    can_drag = staticmethod(lambda: False)

    def enable_row_drag(self):
        self.setDragEnabled(True)
        self.setAcceptDrops(True)
        self.viewport().setAcceptDrops(True)
        self.setDragDropMode(QAbstractItemView.DragDrop)
        self.setDragDropOverwriteMode(False)
        self.setDropIndicatorShown(True)

    def startDrag(self, actions):
        rows = {i.row() for i in self.selectedIndexes()}
        if len(rows) != 1 or 0 in rows or not self.can_drag():
            return
        self._drag_row = rows.pop()
        drag = QDrag(self)
        drag.setMimeData(self.model().mimeData([self.model().index(self._drag_row, 0)]))
        drag.exec(Qt.MoveAction)                # the window does the move (pending), not Qt: no cells change here
        self._drag_row = None

    def _own(self, e):
        return getattr(self, '_drag_row', None) is not None and e.source() is self

    def dragEnterEvent(self, e):
        if self._own(e):
            super().dragEnterEvent(e)
        else:
            e.ignore()                          # ROM files dropped on the list go to the window (add games)

    def dragMoveEvent(self, e):
        if self._own(e):
            super().dragMoveEvent(e)
            e.setDropAction(Qt.MoveAction)
            e.accept()
        else:
            e.ignore()

    def dropEvent(self, e):
        if not self._own(e):
            e.ignore()
            return
        y = e.position().toPoint().y()
        r = self.rowAt(y)
        if r < 0:
            ins = self.rowCount()
        else:
            rect = self.visualRect(self.model().index(r, 0))
            ins = r + 1 if y > rect.center().y() else r
        src = self._drag_row
        e.setDropAction(Qt.IgnoreAction)
        e.accept()
        self.row_dropped.emit(src, ins)

    def event(self, e):
        # an item view takes F2 for itself (cell editing, off here) before window shortcuts see it: F2 renames
        if e.type() == QEvent.ShortcutOverride and e.key() == Qt.Key_F2 and not e.modifiers():
            e.accept()
            return True
        return super().event(e)

    def keyPressEvent(self, e):
        if e.key() == Qt.Key_F2 and not e.modifiers():
            self.rename_requested.emit()
            return
        super().keyPressEvent(e)

    def set_placeholder(self, text):
        self.placeholder = text
        self.viewport().update()

    def paintEvent(self, e):
        super().paintEvent(e)
        if self.rowCount() == 0 and self.placeholder:
            p = QPainter(self.viewport())
            p.setPen(QColor(theme.c('placeholder')))
            r = self.viewport().rect().adjusted(24, 12, -24, -12)
            p.drawText(r, Qt.AlignCenter | Qt.TextWordWrap, self.placeholder)
            p.end()

    def fit_columns(self):
        """Each column as wide as its content; room to spare goes to all of them in proportion to that width
        (a maximised window spreads the columns instead of stretching only the first one)."""
        h = self.horizontalHeader()
        n = self.columnCount()
        if not n:
            return
        want = [max(self.sizeHintForColumn(c), h.sectionSizeHint(c)) + 12 for c in range(n)]
        room = self.viewport().width()
        total = sum(want)
        if room > total:
            extra = room - total
            widths = [w + extra * w // total for w in want]
            widths[-1] += room - sum(widths)        # rounding leftovers
        else:
            # not enough room: the title column gives way first, then the menu name (their texts end in "..."),
            # instead of a horizontal scroll bar
            widths = list(want)
            short = total - room
            for c, least in ((1, 60), (0, 90)):
                if c < n and short > 0:
                    cut = min(short, max(0, widths[c] - least))
                    widths[c] -= cut
                    short -= cut
        for c, w in enumerate(widths):
            h.resizeSection(c, w)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.fit_columns()


class Worker(QObject):
    """Runs one job at a time on its own thread."""
    progress = Signal(object, object, str)
    finished = Signal(str, object)      # job name, result
    failed = Signal(str, str)           # job name, message
    log = Signal(str)
    backed_up = Signal(str)             # support.key of an untested cart whose first full backup is done

    def __init__(self):
        super().__init__()
        self._cancel = False

    def cancel(self):
        # Called from the GUI thread on purpose: a queued call would wait behind the running job.
        self._cancel = True

    error_kind = None       # of the last failure: 'timeout', 'denied', 'busy', 'usb' or 'other' (read by the window)

    @Slot(str, object)
    def run(self, job, arg):
        self._cancel = False
        quiet = job == 'state'      # the background check: the window reports it once, without a traceback
        self.error_kind = None
        try:
            result = getattr(self, 'job_' + job)(arg)
            self.finished.emit(job, result)
        except (BackupError, AddGameError, FlashError) as e:
            self.error_kind = 'other'
            self.failed.emit(job, str(e))
        except usb.core.USBTimeoutError:
            self.error_kind = 'timeout'
            if not quiet:
                self.log.emit(traceback.format_exc())
            self.failed.emit(job, tr('El grabador ha dejado de responder. Desenchúfalo, espera unos segundos y vuelve '
                                     'a enchufarlo, sin sacar la tarjeta. Si estaba escribiendo, al volver te '
                                     'propondrá dejar la tarjeta como estaba antes.'))
        except usb.core.USBError as e:
            self.error_kind = usb_error_kind(e)
            if self.error_kind == 'denied':
                self.failed.emit(job, tr('Linux no deja a tu usuario usar el grabador: falta darle permiso. Se hace una '
                                         'sola vez, con estas órdenes en una terminal:') + '\n\n' + UDEV_COMMANDS
                                 + '\n\n' + tr('Después desenchufa el grabador y vuelve a enchufarlo.'))
            elif self.error_kind == 'busy':
                self.failed.emit(job, tr('El grabador lo está usando otro programa (¿otra ventana de esta app?). '
                                         'Ciérralo y vuelve a intentarlo.'))
            else:
                if not quiet:
                    self.log.emit(traceback.format_exc())
                self.failed.emit(job, tr('Error de USB: {e}', e=e))
        except Exception as e:  # noqa: BLE001
            self.error_kind = 'other'
            if not quiet:
                self.log.emit(traceback.format_exc())
            self.failed.emit(job, f'{type(e).__name__}: {e}')

    def _prog(self, done, total, phase):
        self.progress.emit(int(done), int(total), phase)

    # jobs ----------------------------------------------------------------------------------
    def job_state(self, probe):
        """The writer's state; when it is ready and `probe` is set, also what is in the slot (cart.header_sig,
        only reads) so the window can notice a cartridge going in or out."""
        st = usbdev.state()
        sig = None
        if probe and st == 'warm':
            from .cart import header_sig
            w = usbdev.Writer()
            try:
                w.cmd(b'\x05', settle=0)
                sig = header_sig(w)
                w.cmd(b'\x06', settle=0)
            finally:
                w.release()
        return {'state': st, 'sig': sig}

    def job_wake(self, kind):
        recs = firmware.load(kind or 'original')
        st = usbdev.ensure_warm(recs)
        if st == 'warm':
            self.log.emit(tr('Firmware cargado: el grabador aparece como 0548:1005.'))
            dev = usbdev.find(usbdev.WARM)
            if dev is not None:
                self.log.emit(tr('Firmware en el grabador: {name}', name=usbdev.product_name(dev) or '?'))
                usb.util.dispose_resources(dev)
        return st

    def job_scan(self, _):
        from .cart import header_sig
        with EZCart() as c:
            sig = header_sig(c.w)       # what the list belongs to, as the slot poll sees it
            for off, got, want in c.w.short_reads:
                self.log.emit(f'Short read at {off:#x}: {got} of {want} bytes; read again.')
            if not c.present:
                if c.original:
                    info = dict(c.original, size=original.rom_size(c.w))
                    return {'present': False, 'items': [], 'original': info, 'sig': sig, 'diag': c.diag}
                return {'present': False, 'items': [], 'sig': sig, 'diag': c.diag}
            items = c.items()
            return {'present': True, 'items': items, 'names': c.menu_names(len(items) - 1), 'sig': sig,
                    'cart_bytes': c.size, 'diag': c.diag if c.driver else [], 'support': support.key(c)}

    def job_saves(self, sig):
        """The whole SRAM, for the list's save column and the battery check; only shown, never written back.
        A separate job after the list: the list takes a tenth of a second, the SRAM about 3 s."""
        from .cart import header_sig
        with EZCart() as c:
            if header_sig(c.w) != sig:
                return {'sram': None, 'sig': None}      # another cart went in meanwhile: its own list comes next
            S = c.SRAM_BYTES
            return {'sram': c.read_sram(lambda n: self._prog(n, S, tr('Leyendo las partidas'))), 'sig': sig}

    def job_contacts(self, _):
        return contacts.test()

    def _precheck(self, c):
        """Contact test on an open cart before a long read; raises BackupError if it fails."""
        res = contacts.test(cart=c)
        if not res['ok']:
            raise BackupError(tr('Comprobación de contactos antes de leer: {msg}\n\nNo se ha empezado la lectura.',
                                 msg=contacts.describe(res)))
        self.log.emit(tr('Contactos comprobados: bien.'))

    def job_backup(self, out_dir):
        c = EZCart()
        c.present = c.open()
        try:
            self._precheck(c)
            return backup(out_dir, c.size, progress=self._prog, cancelled=lambda: self._cancel, cart=c)
        finally:
            c.close()

    def job_export(self, arg):
        items, out_dir, names = arg
        c = EZCart()
        c.present = c.open()
        try:
            self._precheck(c)
            return export_items(items, out_dir, progress=self._prog, cancelled=lambda: self._cancel, cart=c,
                                names=names)
        finally:
            c.close()

    install_own_loader = False      # set by the window from the settings before each job
    accepted = frozenset()          # untested cart types (support.key) the user agreed to write, and those
    has_backup = frozenset()        # with a full backup already; set by the window before each job
    snap_dir = None

    def _open_for_write(self):
        c = EZCart()
        c.present = c.open()
        if not c.present:
            c.close()
            raise BackupError(tr('La tarjeta no responde como una EZ-Flash II.'))
        try:
            self._precheck(c)
        except Exception:
            c.close()
            raise
        return c

    def _open_for_edit(self):
        """_open_for_write for the jobs that change the cart. One of a type never tried for real is only
        written if the user agreed to it, and after a full backup (once per type)."""
        c = self._open_for_write()
        try:
            k = support.key(c)
            if not support.is_tested(k):
                if k not in self.accepted:
                    raise BackupError(tr('La lista de la tarjeta ha cambiado; vuelve a leerla.'))
                if k not in self.has_backup:
                    self.log.emit(tr('Tarjeta sin probar ({name}): copia completa antes de la primera grabación…',
                                     name=support.name(k)))
                    out = backup(self.snap_dir, c.size, progress=self._prog, cancelled=lambda: self._cancel, cart=c)
                    self.log.emit(tr('Copia completa guardada en {path}', path=out))
                    self.has_backup = self.has_backup | {k}
                    self.backed_up.emit(k)
                    c.just_backed_up = True
        except Exception:
            c.close()
            raise
        return c

    def _install_own_loader(self, c, snap_dir, force=False):
        """Put the project's loader in place of the EZLoader (item 0) before an edit, if the setting asks for
        it (force: asked for by hand, whatever the setting). No game moves. Called after the optional full
        backup; never by a restore. Returns the snapshot's path, or None when there was nothing to do."""
        if not self.install_own_loader and not force:
            return None
        items = c.items()
        if not items or own_loader.is_current(c.read, items[0]):
            return None
        if not own_loader.fits(items):
            if force:
                raise AddGameError(_loader_past_32())
            self.log.emit(_loader_past_32())
            return None
        p = own_loader.plan_install(c.read, items)
        if own_loader.is_own(items[0]):         # an older version of the own loader: just replace it
            snap = edit.snapshot(c, p.blocks(), snap_dir, tr('antes de actualizar el cargador propio'))
            self.log.emit(tr('Actualizando el cargador propio (instantánea en {snap})…', snap=snap))
        else:
            orig = c.read(0, items[0].size)
            if orig != c.read(0, items[0].size):
                raise BackupError(tr('La tarjeta no se ha leído igual dos veces; no se ha escrito nada.'))
            kept = own_loader.save_original(orig)
            snap = edit.snapshot(c, p.blocks(), snap_dir, tr('antes de instalar el cargador propio'))
            self.log.emit(tr('Instalando el cargador propio en lugar del EZLoader (copia del EZLoader en {path}; '
                             'instantánea en {snap})…', path=kept, snap=snap))
        gaps.apply(c, p, progress=self._prog)
        if not own_loader.is_current(c.read, c.items()[0]):
            raise FlashError(tr('El cargador propio no se ha verificado en la tarjeta.'))
        self.log.emit(tr('Cargador propio instalado y verificado.'))
        from .i18n import current_language
        done = own_loader.write_settings(c, c.items(), current_language())
        if done == 'written':
            self.log.emit(tr('Idioma del menú de la GBA: el de la app (se cambia en la GBA con SELECT).'))
        return snap

    def job_loader(self, snap_dir):
        """Install the loader that comes with the app now, by hand (the edits do it on their own)."""
        self._prog(0, 1, tr('Comprobando la tarjeta…'))
        c = self._open_for_edit()
        try:
            return {'snapshot': self._install_own_loader(c, snap_dir, force=True)}
        finally:
            c.close()

    def _full_backup(self, c, snap_dir):
        self.log.emit(tr('Copia completa antes del cambio (ajuste activado)…'))
        out = backup(snap_dir, c.size, progress=self._prog, cancelled=lambda: self._cancel, cart=c)
        self.log.emit(tr('Copia completa guardada en {path}', path=out))

    def job_save(self, arg):
        """Write the pending changes (draft.py) in one go (save.py), after a snapshot of what changes."""
        d, snap_dir, full, label = arg
        c = self._open_for_edit()
        try:
            if full and not getattr(c, 'just_backed_up', False):
                self._full_backup(c, snap_dir)
            items = c.items()
            install = (self.install_own_loader and bool(items)
                       and not own_loader.is_current(c.read, items[0]))
            if install and (not own_loader.fits(items) or d.end() > own_loader.SEES):
                self.log.emit(_loader_past_32())
                install = False
            p = cartsave.plan(c, d, install_loader=install, progress=self._prog, cancelled=lambda: self._cancel)
            if p.loader_original is not None:
                kept = own_loader.save_original(p.loader_original)
                self.log.emit(tr('El cargador propio sustituye al EZLoader (copia del EZLoader en {path}).',
                                 path=kept))
            if not p.blocks and p.new_sram is None:
                return {'blocks': 0, 'sram': False, 'snapshot': None, 'label': label}
            snap = edit.snapshot_of(p.old, snap_dir, tr('antes de guardar: {label}', label=label),
                                    p.sram if p.new_sram is not None else None)
            self.log.emit(tr('Instantánea de {n} bloque(s) en {path}', n=len(p.old), path=snap))
            cartsave.write(c, p, progress=self._prog)
            if install:
                from .i18n import current_language
                if own_loader.write_settings(c, c.items(), current_language()) == 'written':
                    self.log.emit(tr('Idioma del menú de la GBA: el de la app (se cambia en la GBA con SELECT).'))
            return {'blocks': len(p.blocks), 'sram': p.new_sram is not None, 'snapshot': snap, 'label': label}
        finally:
            c.close()

    def _check_item(self, c, index, title):
        items = c.items()
        if not 1 <= index < len(items) or items[index].title != title:
            raise BackupError(tr('La lista de la tarjeta ha cambiado; vuelve a leerla.'))
        return items

    def job_save_export(self, arg):
        index, title, path = arg
        self._prog(0, 1, tr('Leyendo la partida (1/2)'))
        with EZCart() as c:
            if not c.present:
                raise BackupError(tr('La tarjeta no responde como una EZ-Flash II.'))
            items = self._check_item(c, index, title)
            S = c.SRAM_BYTES
            sram = c.read_sram(lambda n: self._prog(n, 2 * S, tr('Leyendo la partida (1/2)')))
            if sram != c.read_sram(lambda n: self._prog(S + n, 2 * S, tr('Leyendo la partida (2/2)'))):
                raise BackupError(tr('La SRAM no se ha leído igual dos veces; no se ha guardado nada.'))
        data = saves.export_bytes(sram, items, index)
        pathlib.Path(path).write_bytes(data)
        return {'path': path, 'size': len(data)}

    def job_save_export_all(self, arg):
        """Every game's save as its own .sav, plus the whole SRAM; the SRAM is read twice and compared."""
        out_dir, names = arg
        with EZCart() as c:
            if not c.present:
                raise BackupError(tr('La tarjeta no responde como una EZ-Flash II.'))
            items = c.items()
            S = c.SRAM_BYTES
            sram = c.read_sram(lambda n: self._prog(n, 2 * S, tr('Leyendo las partidas (1/2)')))
            if sram != c.read_sram(lambda n: self._prog(S + n, 2 * S, tr('Leyendo las partidas (2/2)'))):
                raise BackupError(tr('La SRAM no se ha leído igual dos veces; no se ha guardado nada.'))
        out = pathlib.Path(out_dir) / time.strftime('partidas-%Y-%m-%d_%H%M%S')
        out.mkdir(parents=True)
        (out / 'sram-completa.bin').write_bytes(sram)
        written = []
        for k, it in enumerate(items):
            if k == 0 or it.is_gap or not it.save_units:
                continue
            base = names.get(it.offset) or it.title or f'juego-{k}'
            safe = ''.join(ch if ch.isalnum() or ch in ' -_.()[]' else '_' for ch in base).strip() or f'juego-{k}'
            path = out / f'{safe}.sav'
            n = 2
            while path.exists():
                path = out / f'{safe} ({n}).sav'
                n += 1
            path.write_bytes(saves.export_bytes(sram, items, k))
            written.append(path.name)
        return {'folder': out, 'files': written}

    def _open_any(self):
        """An EZ-Flash II or an original cart (for the clock)."""
        c = EZCart()
        c.present = c.open()
        if not c.present and not c.original:
            c.close()
            raise BackupError(tr('No hay ninguna tarjeta que responda en el grabador.'))
        return c

    def job_rtc_read(self, _):
        from .rtc import RTC
        c = self._open_any()
        try:
            r = RTC(c)
            status = r.status()
            when, raw = r.read()
            return {'when': when, 'raw': raw.hex(), 'status': status, 'pc': datetime.datetime.now()}
        finally:
            c.close()

    def job_rtc_set(self, when):
        from .rtc import RTC
        c = self._open_any()
        try:
            r = RTC(c)
            # the time it is now, not when the button was clicked (the job may have waited for the state poll)
            r.set(datetime.datetime.now().replace(microsecond=0))
            status = r.status()
            got, raw = r.read()
            return {'when': got, 'raw': raw.hex(), 'status': status, 'pc': datetime.datetime.now(), 'just_set': True}
        finally:
            c.close()

    def _open_original(self, info):
        """An open cart that must be the same original cart as `info` (title, code, header checksum)."""
        c = EZCart()
        c.present = c.open()
        o = c.original
        if not o or (o['code'], o['complement'], o['title']) != (info['code'], info['complement'], info['title']):
            c.close()
            raise BackupError(tr('El cartucho ha cambiado; vuelve a leerlo.'))
        return c

    _save_types = {}    # (code, header checksum, title) -> (label, library): found once per cart

    def _save_type(self, c, info):
        key = (info['code'], info['complement'], info['title'])
        if 'save' not in info and key in self._save_types:
            info['save'], info['lib'] = self._save_types[key]
        if 'save' not in info:
            label, lib = original.find_save_type(
                c.w, info['size'], lambda d, t: self._prog(d, t, tr('Buscando el tipo de partida')))
            info['save'], info['lib'] = label, lib
            self.log.emit(tr('Tipo de partida: {lib}', lib=lib or tr('ninguna')))
        self._save_types[key] = (info['save'], info['lib'])
        return info['save']

    def job_orig_rom(self, arg):
        info, path = arg
        c = self._open_original(info)
        try:
            self._precheck(c)
            rom = original.read_rom(c.w, info['size'], lambda d, t: self._prog(d, t, tr('Leyendo la ROM')),
                                    lambda: self._cancel)
        finally:
            c.close()
        pathlib.Path(path).write_bytes(rom)
        info['save'], info['lib'] = original.save_type(rom)
        sha1 = gamedb.rom_hashes(rom)[1]
        self._save_types[(info['code'], info['complement'], info['title'])] = (info['save'], info['lib'])
        return {'path': path, 'size': len(rom), 'info': info, 'sha1': sha1}

    def job_orig_save_export(self, arg):
        info, path = arg
        c = self._open_original(info)
        try:
            label = self._save_type(c, info)
            self._prog(0, 1, tr('Leyendo la partida'))
            data = original.read_save(c.w, label, lambda d, t: self._prog(d, t, tr('Leyendo la partida')))
        finally:
            c.close()
        pathlib.Path(path).write_bytes(data)
        return {'path': path, 'size': len(data), 'info': info}

    def job_orig_save_import(self, arg):
        info, data, snap_dir = arg
        c = self._open_original(info)
        try:
            self._precheck(c)
            label = self._save_type(c, info)
            if label not in ('SRAM', 'EEPROM', 'FLASH', 'FLASH512', 'FLASH1M'):
                raise BackupError(tr('Importar partidas {save} en cartuchos originales todavía no está hecho.',
                                     save=label or tr('ninguna')))
            self._prog(0, 1, tr('Copiando la partida que hay en el cartucho'))
            old = original.read_save(c.w, label, lambda d, t: self._prog(d, t, tr('Copiando la partida que hay en el cartucho')))
            stamp = time.strftime('%Y-%m-%d_%H%M%S')
            keep = pathlib.Path(snap_dir) / f'partida-original-{info["code"]}-{stamp}.sav'
            keep.write_bytes(old)
            self.log.emit(tr('Partida anterior guardada en {path}', path=keep))
            if label == 'EEPROM':
                size = original.eeprom_size_for_import(c.w)
                data = original.fit_save(data, label, size)
                original.write_eeprom(c.w, data, lambda d, t: self._prog(d, t, tr('Escribiendo la partida')))
            elif label == 'SRAM':
                data = original.fit_save(data, label)
                self._prog(0, 1, tr('Escribiendo la partida'))
                original.write_sram(c.w, data)
            else:
                data = original.fit_save(data, label)
                original.write_flash(c.w, data, label, self._prog)
            self._prog(0, 1, tr('Comprobando la partida'))
            if original.read_save(c.w, label) != data:
                raise BackupError(tr('La partida escrita no coincide al leerla. La anterior está en {path}',
                                     path=keep))
            self._prog(1, 1, tr('Comprobando la partida'))
        finally:
            c.close()
        return {'title': info['title'], 'snapshot': keep, 'info': info}

    def job_restore(self, folder):
        c = self._open_for_edit()
        try:
            return {'changed': edit.restore_snapshot(c, folder, progress=self._prog), 'folder': folder}
        finally:
            c.close()

    def job_restore_backup(self, arg):
        folder, snap_dir = arg
        c = self._open_for_edit()
        try:
            res = edit.restore_backup(c, folder, snap_dir, c.size, progress=self._prog,
                                      cancelled=lambda: self._cancel)
            return dict(res, folder=folder)
        finally:
            c.close()

    def job_assess(self, note):
        """What a cut write left on the cart (journal.assess); reads only."""
        c = self._open_for_write()
        try:
            return {'note': note, 'found': journal.assess(c, note, progress=self._prog)}
        finally:
            c.close()

    def job_recover(self, note):
        """Undo a write that was cut (journal.py)."""
        c = self._open_for_write()
        try:
            return {'changed': journal.undo(c, note, progress=self._prog), 'label': note['label']}
        finally:
            c.close()


class MainWindow(QMainWindow):
    request = Signal(str, object)

    def __init__(self):
        super().__init__()
        self.setWindowTitle(f'EZ-Flash II Writer {__version__}')
        self.resize(900, 620)
        self.settings = paths.settings()
        self.busy = False
        self.job = None
        self._queued = None
        self.state = None
        self.items = []
        self.names = []
        self.sram = None                # SRAM read with the list, for the save column
        self.save_states = {}           # row -> saves.save_state
        self.original = None            # header info of an original (retail) cart in the writer
        self.cart_sig = None            # what the list belongs to (cart.header_sig), for the slot poll
        self.recovery_asked = False     # a cut write (journal.py) was offered for undoing; asked once per time
        self.draft = None               # the pending changes (draft.py); self.items / self.names show them
        self.cart_bytes = CART_BYTES    # the cart's flash, as the last scan found it
        self.cart_key = None            # the cart's type (support.key), None if there is none or it is unknown
        self.unknown_cart = False       # something is in the slot and it was not recognised
        self.accepted = set()           # untested types the user agreed to write, in this run
        self.base_items, self.base_names = [], []     # the list as read from the cart
        self.clock_dlg = None           # the "Reloj de la tarjeta" window while it is open
        self.pending_sig = None

        self.thread = QThread(self)
        self.worker = Worker()
        self.worker.moveToThread(self.thread)
        self.request.connect(self.worker.run)
        self.worker.progress.connect(self.on_progress)
        self.worker.finished.connect(self.on_finished)
        self.worker.failed.connect(self.on_failed)
        self.logfile = None
        self.worker.log.connect(self.append_log)
        self.worker.backed_up.connect(lambda k: self.settings.setValue('untested_backup/' + k, True))
        self.thread.start()

        self._build()
        from .update_dialog import Updater
        self.updater = Updater(self, settings_dialog.get(self.settings, 'language'),
                               settings_dialog.get(self.settings, 'betas'), self.idle)
        self.updater.start_background(settings_dialog.get(self.settings, 'check_updates'))
        if settings_dialog.get(self.settings, 'online_info'):
            self.gameinfo.load()
        self.failures, self.next_try, self.told = 0, 0.0, set()     # see writer_failed
        self.poll = QTimer(self, interval=1500, timeout=self.poll_state)
        self.poll.start()
        self.poll_state()

    # --- UI ----------------------------------------------------------------------------------
    def _card(self):
        f = QFrame(objectName='card')
        lay = QVBoxLayout(f)
        lay.setContentsMargins(16, 14, 16, 14)
        return f, lay

    def _build(self):
        root = QWidget()
        outer = QVBoxLayout(root)
        outer.setContentsMargins(16, 16, 16, 16)
        outer.setSpacing(12)

        # device card
        dev, dl = self._card()
        dl.setContentsMargins(16, 8, 16, 8)
        row = QHBoxLayout()
        row.setSpacing(10)
        self.dot = QLabel('●')
        self.dot.setFont(QFont(self.font().family(), 13))
        # one line: state, then its detail (cut to the width; the whole text is in its tooltip)
        txt = QHBoxLayout()
        txt.setSpacing(12)
        self.dev_title = QLabel('…', objectName='title')
        self.dev_detail = QLabel('', objectName='muted')
        self.dev_detail.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        txt.addWidget(self.dev_title)
        txt.addWidget(self.dev_detail, 1)
        self.fw_btn = QPushButton(tr('Elegir firmware…'), clicked=self.choose_firmware)
        self.driver_btn = QPushButton(
            tr('Instalar driver USB…') if winusb_driver.script() else tr('Abrir web de Zadig'),
            clicked=self.install_driver)
        row.addWidget(self.dot)
        row.addLayout(txt, 1)
        row.addWidget(self.fw_btn)
        row.addWidget(self.driver_btn)
        dl.addLayout(row)
        outer.addWidget(dev)

        # cart card
        cart, cl = self._card()
        head = QHBoxLayout()
        cv = QVBoxLayout()
        self.cart_title = QLabel(tr('Tarjeta'), objectName='title')
        self.cart_detail = QLabel(tr('Sin leer'), objectName='muted')
        # shown when the SRAM read with the list looks like noise (cart battery run out)
        self.battery_warn = QLabel(tr('La SRAM parece llena de datos al azar: es probable que la pila de la tarjeta '
                                      'esté agotada y que las partidas se pierdan al sacarla del grabador o de la '
                                      'consola.'))
        self.battery_warn.setWordWrap(True)
        self.battery_warn.hide()
        cv.addWidget(self.cart_title)
        cv.addWidget(self.cart_detail)
        cv.addWidget(self.battery_warn)
        head.addLayout(cv, 1)
        # the everyday actions; the occasional ones go in the Herramientas menu
        self.scan_btn = QPushButton(tr('Leer tarjeta'), clicked=self.scan)
        self.report_btn = QPushButton(tr('Informar…'), clicked=lambda: self.report_cart())
        self.report_btn.setToolTip(tr('Cuenta cómo funciona la app con esta tarjeta, vaya bien o mal'))
        self.report_btn.hide()
        tools = QMenu(self)
        tools.setToolTipsVisible(True)
        self.backup_act = tools.addAction(tr('Copia de seguridad completa…'), self.do_backup)
        self.restore_act = tools.addAction(tr('Restaurar instantánea…'), self.restore)
        self.restore_backup_act = tools.addAction(tr('Restaurar copia completa…'), self.restore_backup)
        self.restore_backup_act.setToolTip(tr('Vuelve a poner en la tarjeta una copia completa (juegos y partidas)'))
        tools.addSeparator()
        self.compact_act = tools.addAction(tr('Compactar…'), self.compact)
        self.compact_act.setToolTip(tr('Junta los juegos para que los huecos libres queden al final'))
        self.loader_act = tools.addAction(tr('Actualizar el cargador…'), self.update_loader)
        self.loader_act.setToolTip(tr('Graba en la tarjeta el menú de la GBA que trae esta versión de la app'))
        self.saves_all_act = tools.addAction(tr('Exportar todas las partidas…'), self.export_all_saves)
        self.clock_act = tools.addAction(tr('Reloj de la tarjeta…'), self.cart_clock)
        self.contacts_act = tools.addAction(tr('Comprobar contactos'), self.check_contacts)
        tools.addSeparator()
        tools.addAction(tr('Abrir la carpeta de instantáneas'),
                        lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.snap_dir()))))
        tools.addAction(tr('Abrir la carpeta de registros'), self.open_log_dir)
        self.tools_btn = QPushButton(tr('Herramientas'))
        self.tools_btn.setMenu(tools)
        self.add_btn = QPushButton(tr('Añadir juegos…'), objectName='primary', clicked=self.add_game)
        for b in (self.report_btn, self.scan_btn, self.tools_btn, self.add_btn):
            head.addWidget(b)
        cl.addLayout(head)
        # the games' space (32 MB) and, to its right and smaller, the saves' own space (the SRAM)
        self.usage = UsageBar(CART_BYTES)
        self.save_usage = UsageBar(SRAM_UNITS * saves.UNIT)
        self.save_usage.part_clicked.connect(lambda k: self.select_from_bar(k) if k >= 0 else None)
        # pending changes: what is waiting to be written, and the buttons that write or drop it
        self.pending_row = QWidget()
        pend = QHBoxLayout(self.pending_row)
        pend.setContentsMargins(0, 0, 0, 0)
        self.pending_label = QLabel('', objectName='pending')
        self.pending_label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        pend.addWidget(self.pending_label, 1)
        self.undo_btn = QPushButton(tr('Deshacer'), clicked=self.undo_change)
        self.undo_btn.setToolTip(tr('Deshace el último cambio pendiente (Ctrl+Z)'))
        self.discard_btn = QPushButton(tr('Descartar'), clicked=self.discard_changes)
        self.discard_btn.setToolTip(tr('Olvida todos los cambios pendientes: la tarjeta no se toca'))
        self.save_btn = QPushButton(tr('Guardar en la tarjeta'), objectName='primary', clicked=self.save_changes)
        self.save_btn.setToolTip(tr('Graba todos los cambios pendientes de una vez (Ctrl+S)'))
        self.compare_btn = QPushButton(tr('Comparar'), checkable=True, toggled=self.show_compare)
        self.compare_btn.setToolTip(tr('Muestra debajo la tarjeta como está ahora, para compararla con cómo quedará'))
        self.compare_btn.blockSignals(True)
        self.compare_btn.setChecked(self.settings.value('compare_view', False, type=bool))
        self.compare_btn.blockSignals(False)
        for b in (self.compare_btn, self.undo_btn, self.discard_btn, self.save_btn):
            pend.addWidget(b)
        self.pending_row.hide()
        QShortcut(QKeySequence('Ctrl+Z'), self, self.undo_change)
        QShortcut(QKeySequence('Ctrl+S'), self, self.save_changes)
        # what can be done with the selected row(s): always there, so the table does not jump
        sel_row = QWidget()
        sel = QHBoxLayout(sel_row)
        sel.setContentsMargins(0, 0, 0, 0)
        self.sel_label = QLabel('', objectName='muted')
        self.sel_label.setTextFormat(Qt.RichText)
        self.sel_label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        sel.addWidget(self.sel_label, 1)
        self.export_btn = QPushButton(tr('Exportar ROM…'), clicked=self.export)
        self.save_export_btn = QPushButton(tr('Exportar partida…'), clicked=self.export_save)
        self.save_import_btn = QPushButton(tr('Importar partida…'), clicked=self.import_save)
        self.remove_btn = QPushButton(tr('Quitar…'), objectName='danger', clicked=self.remove_selected)
        # rows are dragged to their new place (or moved one place with Ctrl+Up / Ctrl+Down); "Cambiar" renames or
        # replaces the selected game
        QShortcut(QKeySequence('Ctrl+Up'), self, lambda: self.move_selected(-1))
        QShortcut(QKeySequence('Ctrl+Down'), self, lambda: self.move_selected(+1))
        change = QMenu(self)
        self.rename_act = change.addAction(tr('Renombrar…'), self.rename_selected)
        self.rename_act.setToolTip(tr('Cambia el nombre que sale en el menú de la GBA'))
        self.rename_act.setShortcut(QKeySequence(Qt.Key_F2))     # shown in the menu; works anywhere in the window
        self.rename_act.setShortcutContext(Qt.WindowShortcut)
        self.addAction(self.rename_act)
        self.replace_act = change.addAction(tr('Sustituir por otro juego…'), self.replace_selected)
        self.replace_act.setToolTip(tr('Pone otro juego del mismo tamaño o menor en su sitio'))
        change.setToolTipsVisible(True)
        self.change_btn = QPushButton(tr('Cambiar'))
        self.change_btn.setMenu(change)
        self.sel_buttons = (self.change_btn, self.export_btn, self.save_export_btn, self.save_import_btn,
                            self.remove_btn)
        for b in self.sel_buttons:
            sel.addWidget(b)
        sel_row.setMinimumHeight(self.remove_btn.sizeHint().height())
        self.table = ListTable(0, 7)
        self.table.rename_requested.connect(self.rename_selected)
        self.table.row_dropped.connect(self.row_dropped)
        self.table.can_drag = lambda: (self.draft is not None and not self.original and self.state == 'warm'
                                       and self.idle())
        self.table.setTextElideMode(Qt.ElideRight)
        self.table.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.table.setHorizontalHeaderLabels([tr('Nombre en el menú'), tr('Título'), tr('Código'), tr('Tamaño'),
                                              tr('Posición'), tr('Cabecera'), tr('Partida')])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
        self.table.horizontalHeader().setStretchLastSection(False)
        self.table.verticalHeader().hide()
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.enable_row_drag()
        self.table.setShowGrid(False)
        self.table.setAlternatingRowColors(True)
        self.table.itemSelectionChanged.connect(self.update_buttons)
        self.table.itemSelectionChanged.connect(self.show_selection_in_bar)
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self.table_menu)
        self.usage.part_clicked.connect(self.select_from_bar)

        self.log = QPlainTextEdit(readOnly=True)
        self.log.setMaximumBlockCount(2000)
        self.log.setPlaceholderText(tr('Registro'))
        self.gameinfo = GameInfo(self)
        self.gameinfo.loaded.connect(lambda _: self.refresh_info(full=True))
        self.panel = InfoPanel(self.gameinfo)
        self.panel.enable_requested.connect(self.enable_online_info)
        # comparison (pending changes): the cart as it is now, under the list as it will be
        self.now_table = ListTable(0, 7)
        self.now_table.setHorizontalHeaderLabels([tr('Nombre en el menú'), tr('Título'), tr('Código'), tr('Tamaño'),
                                                  tr('Posición'), tr('Cabecera'), tr('Partida')])
        for t in (self.now_table,):
            t.setTextElideMode(Qt.ElideRight)
            t.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
            t.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
            t.horizontalHeader().setStretchLastSection(False)
            t.verticalHeader().hide()
            t.setSelectionBehavior(QAbstractItemView.SelectRows)
            t.setSelectionMode(QAbstractItemView.SingleSelection)
            t.setEditTriggers(QAbstractItemView.NoEditTriggers)
            t.setShowGrid(False)
            t.setAlternatingRowColors(True)
        self.now_table.itemSelectionChanged.connect(self.now_selected)
        self.now_usage = UsageBar(CART_BYTES)
        self.now_usage.part_clicked.connect(lambda k: self.now_table.selectRow(k) if k >= 0
                                            else self.now_table.clearSelection())
        self.will_label = QLabel(tr('Cómo quedará al guardar'), objectName='section')
        now_box = QWidget()
        nb = QVBoxLayout(now_box)
        nb.setContentsMargins(0, 6, 0, 0)
        self.now_label = QLabel(tr('Ahora en la tarjeta'), objectName='section')
        nb.addWidget(self.now_label)
        self.now_save_usage = UsageBar(SRAM_UNITS * saves.UNIT)
        nb.addLayout(self.bars_row(self.now_usage, self.now_save_usage))
        self.now_save_usage.part_clicked.connect(lambda k: self.now_table.selectRow(k) if k >= 0 else None)
        nb.addWidget(self.now_table, 1)
        lists = QWidget()
        ll = QVBoxLayout(lists)
        ll.setContentsMargins(0, 0, 0, 0)
        ll.addWidget(self.pending_row)
        ll.addWidget(self.will_label)
        ll.addLayout(self.bars_row(self.usage, self.save_usage))
        ll.addWidget(sel_row)
        self.lists_split = QSplitter(Qt.Vertical)
        self.lists_split.addWidget(self.table)
        self.lists_split.addWidget(now_box)
        self.lists_split.setCollapsible(0, False)
        ll.addWidget(self.lists_split, 1)
        self.now_box = now_box
        now_box.hide()
        self.will_label.hide()
        self.info_now = None            # a row of the "now" list whose game the info panel shows
        top = QSplitter(Qt.Horizontal)
        top.addWidget(lists)
        top.addWidget(self.panel)
        top.setStretchFactor(0, 1)
        top.setCollapsible(0, False)
        split = QSplitter(Qt.Vertical)
        split.addWidget(top)
        split.addWidget(self.log)
        split.setSizes([480, 90])
        cl.addWidget(split, 1)
        outer.addWidget(cart, 1)

        # progress row
        pr = QHBoxLayout()
        self.bar = QProgressBar(maximum=1000, textVisible=True)
        self.bar.setFormat('')
        # a lambda runs in this (GUI) thread; connecting the worker's method directly would queue the
        # call on the worker thread, which is busy with the job and only sees it once the job is over
        self.cancel_btn = QPushButton(tr('Cancelar'), clicked=lambda: self.cancel_job())
        pr.addWidget(self.bar, 1)
        pr.addWidget(self.cancel_btn)
        outer.addLayout(pr)
        self.set_progress_visible(False)

        self.setCentralWidget(root)
        self.setAcceptDrops(True)
        self.snap_label = QLabel('', objectName='muted')
        self.statusBar().addWidget(self.snap_label)
        settings = QAction(tr('Ajustes…'), self, triggered=self.open_settings)
        settings.setMenuRole(QAction.MenuRole.PreferencesRole)
        settings.setShortcut(QKeySequence(QKeySequence.StandardKey.Preferences))
        about = QAction(tr('Acerca de'), self, triggered=self.about)
        about.setMenuRole(QAction.MenuRole.AboutRole)
        from .about_dialog import DISCORD, DISCORD_BUGS, ISSUES, PROJECT

        def link(text, url):
            return QAction(text, self, triggered=lambda: QDesktopServices.openUrl(QUrl(url)))
        if sys.platform != 'darwin':
            self.menuBar().addAction(settings)
        help_menu = self.menuBar().addMenu(tr('Ayuda'))
        help_menu.addAction(link(tr('Página del proyecto'), PROJECT))
        help_menu.addAction(link(tr('Servidor de Discord'), DISCORD))
        help_menu.addSeparator()
        help_menu.addAction(QAction(tr('Informar de cómo funciona esta tarjeta…'), self,
                                    triggered=lambda: self.report_cart()))
        help_menu.addAction(link(tr('Informar de un problema en GitHub'), ISSUES))
        help_menu.addAction(link(tr('Informar de un problema en Discord'), DISCORD_BUGS))
        help_menu.addSeparator()
        if sys.platform == 'darwin':
            # the macOS menu bar shows menus only, never bare actions: the roles move Settings and About from
            # this menu into the application menu (EZ-Flash II Writer > Settings…, Cmd+,)
            help_menu.addAction(settings)
        help_menu.addAction(about)
        self.update_buttons()

    @staticmethod
    def bars_row(games, saves_bar):
        """The games' bar and, to its right and a quarter as wide, the saves' bar, each with a small label."""
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(16)
        for bar, text, tip, stretch in (
                (games, tr('Juegos'), tr('Espacio para juegos en la tarjeta'), 4),
                (saves_bar, tr('Partidas'), tr('Espacio para partidas en la SRAM de la tarjeta (252 KB)'), 1)):
            col = QVBoxLayout()
            col.setContentsMargins(0, 0, 0, 0)
            col.setSpacing(0)
            label = QLabel(text, objectName='caption')
            label.setToolTip(tip)
            col.addWidget(label)
            col.addWidget(bar)
            row.addLayout(col, stretch)
        return row

    def apply_theme(self):
        """Apply the theme from the settings now (after Ajustes, or when the system changes mode)."""
        theme.apply(QApplication.instance(), settings_dialog.get(self.settings, 'theme'),
                    settings_dialog.get(self.settings, 'accent'))
        self.fill_table()               # the colour dots are drawn per theme
        self.usage.update()
        self.save_usage.update()
        self.show_state(self.state) if self.state else None

    def set_progress_visible(self, on):
        for w in (self.bar, self.cancel_btn):
            w.setVisible(on)

    def cancel_job(self):
        self.worker.cancel()
        self.cancel_btn.setEnabled(False)
        self.bar.setFormat(tr('Cancelando…'))

    def append_log(self, text):
        self.log.appendPlainText(text.rstrip())
        if self.logfile is None:
            self.logfile = logfile.LogFile(self.log_dir(), f'EZ-Flash II Writer {__version__} ({sys.platform})')
        self.logfile.append(text)

    def log_dir(self):
        return pathlib.Path(self.snap_dir()) / 'logs'

    def update_buttons(self):
        ready = self.state == 'warm' and self.idle()   # the 1.5 s state poll must not blink the buttons
        self.scan_btn.setEnabled(ready)
        self.report_btn.setVisible(self.state == 'warm' and (self.untested() or self.unknown_cart))
        self.tools_btn.setEnabled(ready)
        self.contacts_act.setEnabled(ready)
        self.backup_act.setEnabled(ready and not self.original)
        self.clock_act.setEnabled(ready and bool(self.items or self.original))
        self.saves_all_act.setEnabled(ready and not self.original
                                      and any(not it.is_gap and it.save_units for it in self.items[1:]))
        pending = bool(self.draft and self.draft.pending())
        self.restore_act.setEnabled(ready and not self.original and not pending)
        self.restore_backup_act.setEnabled(ready and not self.original and not pending)
        for a in (self.restore_act, self.restore_backup_act, self.loader_act):
            a.setToolTip(tr('Guarda o descarta antes los cambios pendientes') if pending else '')
        self.compact_act.setEnabled(ready and self.draft is not None and any(it.is_gap for it in self.items[1:]))
        self.pending_row.setVisible(pending)
        if pending != self.now_box.isVisible() and (self.compare_btn.isChecked() or not pending):
            self.show_compare()
        for b in (self.undo_btn, self.discard_btn, self.save_btn):
            b.setEnabled(ready)
        self.loader_act.setEnabled(ready and bool(self.items) and not self.original and not pending)
        self.add_btn.setEnabled(ready and len(self.items) >= 1)
        self.update_selection_bar(ready)
        n = len(edit.list_snapshots(self.snap_dir()))
        self.snap_label.setText(tr('Instantáneas: {n} de {keep} como máximo · {path}', n=n, keep=self.snap_keep(),
                                   path=self.snap_dir()))
        self.update_placeholder()
        self.fw_btn.setVisible(self.state == 'cold-nofirmware')
        self.driver_btn.setVisible(bool(self.state and self.state.endswith('nodriver')))

    def update_selection_bar(self, ready):
        rows = sorted(i.row() for i in self.table.selectionModel().selectedRows())
        if self.original:
            o = self.original
            show = set()
            if rows:
                save = o.get('lib') or (tr('sin partida') if 'save' in o else tr('partida sin comprobar'))
                text = f'<b>{html.escape(o["title"])}</b> · {html.escape(o["code"])} · {human(o["size"])} · {save}'
                show = {self.export_btn, self.save_export_btn, self.save_import_btn}
                if 'save' in o and not o['save']:
                    show = {self.export_btn}
            else:
                text = tr('Selecciona el juego para ver lo que puedes hacer con él.')
            self.sel_label.setText(text)
            self.export_btn.setText(tr('Exportar ROM…'))
            for b in self.sel_buttons:
                b.setVisible(b in show)
                b.setEnabled(ready)
            return
        rows = [r for r in rows if r < len(self.items)]
        show = set()
        if not rows:
            text = tr('Selecciona un juego para ver lo que puedes hacer con él.') if self.items else ''
        elif len(rows) > 1:
            text = tr('{n} seleccionados', n=len(rows))
            if any(r == 0 or not self.items[r].is_gap for r in rows):
                show.add(self.export_btn)
        else:
            r = rows[0]
            it = self.items[r]
            if r == 0:
                text = f'<b>{tr("Cargador")}</b> · {human(it.size)}'
                show.add(self.export_btn)
            elif it.is_gap:
                text = f'<b>{tr("Hueco libre")}</b> · {human(it.size)}'
            else:
                show.add(self.change_btn)
                text = (f'<b>{html.escape(self.game_name(r))}</b> · {html.escape(it.title)} {html.escape(it.code)}'
                        f' · {human(it.size)}')
                on_cart = self.entry(r) is not None and self.entry(r).kind == 'cart'
                if it.save_units:
                    text += ' · ' + tr('partida de {size}', size=human(it.save_units * saves.UNIT))
                    show.add(self.save_import_btn)
                    if on_cart and self.entry(r).save is None:
                        show.add(self.save_export_btn)
                show.add(self.remove_btn)
                if on_cart:
                    show.add(self.export_btn)
                if self.entry(r) is not None and self.entry(r).kind != 'cart':
                    text += ' · <i>' + tr('pendiente de grabar') + '</i>'
        self.sel_label.setText(text)
        self.export_btn.setText(tr('Exportar ROMs…') if len(rows) > 1 else tr('Exportar ROM…'))
        for b in self.sel_buttons:
            b.setVisible(b in show)
            b.setEnabled(ready)

    def can_move(self, r, step):
        n, j = len(self.items), r + step
        return (self.draft is not None and 1 <= r < n and 1 <= j < n
                and not (self.items[r].is_gap and j == n - 1))

    def show_state(self, st):
        changed = st != self.state
        self.state = st
        title, detail, color = STATE_TEXT.get(st, (st, '', '#7a7f87'))
        title, detail = tr(title), (tr(detail) if detail else '')
        self.dev_title.setText(title)
        if not detail:
            product = usbdev.warm_product()
            if product == usbdev.OPEN_PRODUCT:
                detail = tr('EZ-Writer conectado, con el firmware propio.')
            elif product == 'EZ-Writer fujitsu':
                detail = tr('EZ-Writer conectado, con el firmware original de EZClient.')
            elif product:
                detail = tr('EZ-Writer conectado (firmware «{name}»).', name=product)
            else:
                detail = tr('EZ-Writer conectado.')
            # the firmware stays in the writer while it has power: a change in Ajustes waits for a replug
            loaded = {usbdev.OPEN_PRODUCT: 'open', 'EZ-Writer fujitsu': 'original'}.get(product)
            wanted = settings_dialog.get(self.settings, 'firmware')
            if loaded and wanted != loaded:
                detail += ' ' + (tr('Para usar el original de EZClient, desenchufa el grabador y vuelve a enchufarlo.')
                                 if wanted == 'original' else
                                 tr('Para usar el propio, desenchufa el grabador y vuelve a enchufarlo.'))
        self.dev_detail.setText(detail)
        self.dev_detail.setToolTip(self.dev_detail.text())
        self.dot.setStyleSheet(f'color: {color};')
        if changed:
            self.append_log(tr('Estado del grabador: {state}.', state=title))
            if st != 'warm':
                self.items = []
                self.cart_key, self.unknown_cart = None, False
                self.sram = None
                self.save_states = {}
                self.show_battery_warning()
                self.original = None
                self.fill_table()
                self.cart_detail.setText(tr('Sin leer'))
        self.update_buttons()
        self.update_placeholder()
        if changed and st == 'warm':
            self.scan(auto=True)

    # --- jobs ----------------------------------------------------------------------------------
    def idle(self):
        """No job the user can see: nothing running, or only the background state poll."""
        return not self.busy or self.job == 'state'

    def _run_queued(self):
        if self._queued and not self.busy:
            job, arg, progress, auto = self._queued
            self._queued = None
            self.start(job, arg, progress, auto)

    def untested(self):
        """The cart in the writer can be written, but no cart of its type has been tried for real."""
        return self.cart_key is not None and not support.is_tested(self.cart_key)

    def confirm_untested(self):
        """Before the first write of a run to a cart of an untested type: what may happen. True to go on."""
        k = self.cart_key
        if not self.untested() or k in self.accepted:
            return True
        text = (tr('Tu tarjeta ({name}) es de un tipo que no se ha probado nunca con una tarjeta real: solo se ha '
                   'comparado, en un simulador, con lo que hace el programa original (EZClient).',
                   name=support.name(k)) + '\n\n'
                + tr('¿Puede romperse la tarjeta? No debería: la app solo borra y graba su contenido, como hacía '
                     'EZClient, y no usa ninguna orden que la bloquee para siempre. Pero sin haberla probado no se '
                     'puede garantizar.') + '\n\n'
                + tr('Lo que sí puede pasar es que la grabación falle y se pierdan los juegos y las partidas.'))
        if self.settings.value('untested_backup/' + k, False, type=bool):
            text += ' ' + tr('Ya se hizo una copia completa de una tarjeta de este tipo; si esta es otra o ha '
                             'cambiado, haz una nueva antes de seguir (Herramientas).')
        else:
            text += ' ' + tr('Por eso antes se hace una copia completa (unos {min} minutos): si no termina bien, no '
                             'se graba nada.', min=support.backup_minutes(self.cart_bytes))
        box = QMessageBox(QMessageBox.Warning, tr('Tarjeta sin probar'), text, parent=self)
        go = box.addButton(tr('Entendido, grabar'), QMessageBox.AcceptRole)
        no = box.addButton(tr('No grabar'), QMessageBox.RejectRole)
        box.setDefaultButton(no)
        box.setEscapeButton(no)
        box.exec()
        if box.clickedButton() is not go:
            return False
        self.accepted.add(k)
        return True

    def result_box(self, icon, title, text, result):
        """A message with how a job ended; for an untested cart, with a button to report it."""
        box = QMessageBox(icon, title, text, QMessageBox.Ok, self)
        rep = None
        if self.untested():
            box.setInformativeText(tr('Nadie ha confirmado todavía cómo va la app con este tipo de tarjeta. ¿Nos '
                                      'cuentas el resultado? Ayuda tanto si ha ido bien como si no.'))
            rep = box.addButton(tr('Informar…'), QMessageBox.ActionRole)
        box.exec()
        if rep is not None and box.clickedButton() is rep:
            self.report_cart(result)

    def report_cart(self, result=''):
        """Copy the log and open the report form. Nothing is sent by the app."""
        box = QMessageBox(QMessageBox.Information, tr('Informar de cómo funciona esta tarjeta'),
                          tr('Se copiará el registro al portapapeles y se abrirá la página para enviar el informe: '
                             'pega allí el registro. La app no envía nada por su cuenta.') + '\n\n'
                          + tr('El registro contiene nombres de juegos y carpetas: revísalo y quita lo que no quieras '
                               'compartir.'), parent=self)
        github = box.addButton('GitHub', QMessageBox.AcceptRole)
        discord = box.addButton('Discord', QMessageBox.AcceptRole)
        box.addButton(QMessageBox.Cancel)
        box.exec()
        if box.clickedButton() not in (github, discord):
            return
        head = f'EZ-Flash II Writer {__version__} ({sys.platform}), cart: {self.cart_key or "not recognised"}\n'
        QApplication.clipboard().setText(head + support.report_log(self.log.toPlainText(), str(pathlib.Path.home())))
        from .about_dialog import DISCORD_BUGS
        url = DISCORD_BUGS if box.clickedButton() is discord else support.report_url(__version__, self.cart_key, result)
        QDesktopServices.openUrl(QUrl(url))

    def start(self, job, arg=None, progress=False, auto=False):
        if job in WRITE_JOBS and not self.confirm_untested():
            self.append_log(tr('No se ha grabado nada.'))
            return
        if self.clock_dlg and job in ('rtc_read', 'rtc_set'):
            self.clock_dlg.busy(True)
        if self.busy and self.job == 'state' and job != 'state':
            # a click during the background poll: run it as soon as the poll is done
            self._queued = (job, arg, progress, auto)
            return
        label = self.write_label(job, arg)
        if label and journal.pending(self.snap_dir()):
            # an earlier write was cut and not settled: settle it first, or the new note would hide it
            self.recovery_asked = False
            self.offer_recovery()
            if journal.pending(self.snap_dir()) or not self.idle():
                if not self.busy:
                    self.append_log(tr('Antes de escribir en la tarjeta hay que resolver la escritura sin terminar.'))
                return
        self.busy = True
        self.job = job
        self.job_auto = auto
        self.worker.install_own_loader = settings_dialog.get(self.settings, 'own_loader')
        self.worker.accepted = frozenset(self.accepted)
        self.worker.has_backup = frozenset(k for k in self.accepted
                                           if self.settings.value('untested_backup/' + k, False, type=bool))
        self.worker.snap_dir = self.snap_dir()
        if label:       # a write to the cart: noted until it ends, so a cut one is known after a replug
            journal.begin(self.snap_dir(), job, label, redo=arg if job == 'restore' else None)
        self.set_progress_visible(progress)
        if progress:
            self.bar.setRange(0, 0)     # "working" animation until the job reports its first step
        self.bar.setValue(0)
        self.bar.setFormat('')
        self.cancel_btn.setEnabled(True)
        self._rate = deque()            # (time, bytes done) over the last few seconds
        self.update_buttons()
        self.request.emit(job, arg)

    @staticmethod
    def write_label(job, arg):
        """What a job that writes to the cart does, in words for the journal; None for the other jobs."""
        if job == 'save':
            return arg[3]
        return {'loader': tr('actualizar el cargador'),
                'restore': tr('restaurar una instantánea'),
                'restore_backup': tr('restaurar una copia completa')}.get(job)

    def offer_recovery(self):
        """If a write to the cart was cut, find out what it left (a read-only job) and then ask (once)."""
        if self.recovery_asked or not self.idle() or self.state != 'warm' or self.original:
            return
        note = journal.pending(self.snap_dir())
        if not note:
            return
        self.recovery_asked = True
        self.append_log(tr('Una escritura no terminó ({label}): comparando la tarjeta con su instantánea…',
                           label=note['label']))
        self.start('assess', note, progress=True)

    def ask_recovery(self, note, found):
        """The question about a cut write, with what it actually left on the cart (journal.assess)."""
        if found['state'] == 'same':
            journal.end(self.snap_dir())
            self.append_log(tr('La escritura cortada ({label}) no llegó a cambiar nada: la tarjeta está como antes.',
                               label=note['label']))
            return
        when = datetime.datetime.strptime(note['start'], journal.STAMP).strftime('%d/%m/%Y %H:%M')
        text = tr('Una escritura en la tarjeta no terminó: {label} ({when}).', label=note['label'], when=when)
        if found['state'] == 'free':
            text += '\n\n' + tr('La lista de juegos, el cargador y las partidas están como antes. El corte solo dejó '
                                'restos en el espacio libre, que no salen en el menú y se borran al añadir el '
                                'siguiente juego. Puedes dejar la tarjeta así sin problema.')
        else:
            text += '\n\n' + tr('La lista de juegos, el cargador o las partidas se quedaron a medio cambiar ({n} '
                                'bloque(s) distintos). Así la tarjeta puede no arrancar o tener un juego roto: '
                                'conviene deshacerlo.', n=found['blocks'])
        if note.get('redo'):
            text += '\n\n' + tr('«Terminar la restauración» vuelve a restaurar la instantánea {path}.',
                                path=note['redo'])
            undo_label = tr('Terminar la restauración')
        else:
            text += '\n\n' + tr('«Deshacer lo que se grabó» devuelve los bloques que tocó a como estaban al empezar, '
                                'desde sus instantáneas. «No tocar la tarjeta» no escribe nada.')
            undo_label = tr('Deshacer lo que se grabó')
        text += ' ' + tr('Hazlo con la misma tarjeta en el grabador.')
        recommended = found['state'] == 'list'
        box = QMessageBox(QMessageBox.Warning if recommended else QMessageBox.Information,
                          tr('Escritura sin terminar'), text, parent=self)
        undo_btn = box.addButton(undo_label + (tr(' (recomendado)') if recommended else ''), QMessageBox.AcceptRole)
        keep_btn = box.addButton(tr('No tocar la tarjeta'), QMessageBox.DestructiveRole)
        box.addButton(tr('Más tarde'), QMessageBox.RejectRole)
        box.setDefaultButton(undo_btn if recommended else keep_btn)
        box.exec()
        if box.clickedButton() is undo_btn:
            self.append_log(tr('Deshaciendo la escritura sin terminar ({label})…', label=note['label']))
            self.start('recover', note, progress=True)
        elif box.clickedButton() is keep_btn:
            journal.end(self.snap_dir())
            self.append_log(tr('Escritura sin terminar descartada: la tarjeta se queda como está.'))

    def poll_state(self):
        if not self.busy and not self._queued:
            probe = self.state == 'warm' and settings_dialog.get(self.settings, 'auto_read')
            self.start('state', probe)

    def writer_failed(self):
        """The writer failed: what the app does by itself when it sees it (load the firmware, read the cart)
        waits longer after each failure in a row, up to 30 s, instead of failing again at every poll."""
        self.failures += 1
        self.next_try = time.monotonic() + min(30, 2 ** self.failures)

    def writer_works(self):
        self.failures, self.next_try = 0, 0.0

    def slot_seen(self, sig):
        """A slot poll result. The list follows the slot once the same change has been seen twice in a row,
        so a cartridge half way in or a flaky contact does not reload it."""
        if sig is None or sig == self.cart_sig:
            self.pending_sig = None
            return
        if sig != self.pending_sig:
            self.pending_sig = sig
            return
        self.pending_sig = None
        self.cart_sig = sig
        if sig == 'none':
            self.items, self.names, self.original = [], [], None
            self.cart_key, self.unknown_cart = None, False
            self.fill_table()
            self.cart_title.setText(tr('Tarjeta'))
            self.cart_detail.setText(tr('No hay ninguna tarjeta en el grabador.'))
            self.append_log(tr('Tarjeta sacada.'))
            self.update_buttons()
        else:
            self.append_log(tr('Tarjeta nueva en el grabador: leyéndola…'))
            self.scan(auto=True)

    def on_progress(self, done, total, phase):
        total = max(total, 1)
        self.bar.setMaximum(1000)
        self.bar.setValue(int(done * 1000 / total))
        if not self.cancel_btn.isEnabled():
            return                      # keep showing «Cancelando…»
        text = f'{phase} · {human_amount(done, total)} · {done * 100 // total} %'
        # speed over the last 3 s, only for byte transfers (not block or item counts)
        now, r = time.monotonic(), self._rate
        if r and done < r[-1][1]:
            r.clear()
        r.append((now, done))
        while len(r) > 2 and now - r[0][0] > 3:
            r.popleft()
        dt = now - r[0][0]
        if total >= 64 * 1024 and dt >= 0.5 and done > r[0][1]:
            text += f' · {human((done - r[0][1]) / dt)}/s'
        self.bar.setFormat(text)

    def on_finished(self, job, result):
        self.busy = False
        QTimer.singleShot(0, self._run_queued)
        self.set_progress_visible(False)
        if job != 'state':
            self.writer_works()
        if job in ('rtc_read', 'rtc_set'):
            if self.clock_dlg:
                self.clock_dlg.show_result(result)
            if job == 'rtc_set':
                self.append_log(tr('Reloj de la tarjeta puesto en hora: {when}', when=result['when']))
            self.update_buttons()
            return
        if job in WRITE_JOBS + ('recover',):
            journal.end(self.snap_dir())
        if job == 'state':
            st = result['state']
            if st == 'absent':
                self.writer_works()     # a replug starts afresh
                self.told.clear()
            elif ((st == 'cold' or st == 'warm' != self.state) and time.monotonic() < self.next_try):
                self.update_buttons()   # it failed a moment ago: its card stays until the next try
                return
            if st == 'cold':
                self.show_state('cold')
                self.start('wake', settings_dialog.get(self.settings, 'firmware'), auto=True)
                return
            self.show_state(st)
            if st == 'warm' and settings_dialog.get(self.settings, 'auto_read'):
                self.slot_seen(result['sig'])
        elif job == 'wake':
            self.show_state(result)
        elif job == 'scan':
            self.cart_sig = result.get('sig')
            self.pending_sig = None
            self.sram, self.save_states = None, {}      # filled by the 'saves' job that follows
            self.original = result.get('original')
            self.cart_bytes = result.get('cart_bytes', CART_BYTES)
            self.cart_key = result.get('support')
            self.unknown_cart = not result['present'] and not self.original and result.get('sig') != 'none'
            self.usage.total = self.now_usage.total = self.cart_bytes
            self.take_list(result['items'], result.get('names', []))
            row, self.select_after_scan = getattr(self, 'select_after_scan', None), None
            if row is not None and row < len(self.items):
                self.select_from_bar(row)
            if self.original:
                o = self.original
                self.cart_title.setText(tr('Cartucho original'))
                self.cart_detail.setText(f'{o["title"]} ({o["code"]}) · ' + tr('ROM de {size}', size=human(o['size'])))
                self.append_log(tr('Cartucho original: {title} ({code}), ROM de {size}.', title=o['title'],
                                   code=o['code'], size=human(o['size'])))
                self.table.selectRow(0)
            elif not result['present']:
                for line in result.get('diag', []):
                    self.append_log(line)
                self.cart_title.setText(tr('Tarjeta'))
                self.cart_detail.setText(tr('No responde como una EZ-Flash II. ¿Está bien insertada? '
                                            'Si se lee mal, limpia los contactos con alcohol isopropílico.')
                                         + (' ' + tr('Si está limpia y sigue igual, pulsa «Informar…».')
                                            if self.unknown_cart else ''))
            else:
                for line in result.get('diag', []):     # the flash family, when it is not the usual AMD pair
                    self.append_log(line)
                title = 'EZ-Flash II · ' + size_name(self.cart_bytes)
                if self.untested():
                    title += ' · ' + tr('sin probar')
                    self.append_log(tr('Tarjeta de un tipo sin probar con una tarjeta real: {name} ({key}). Leerla y '
                                       'hacer copias no la cambia; antes de la primera grabación se hace una copia '
                                       'completa.', name=support.name(self.cart_key), key=self.cart_key))
                self.cart_title.setText(title)
                self.update_detail()
                if any(it.save_units for it in self.items[1:]):
                    QTimer.singleShot(0, lambda sig=self.cart_sig: self.read_saves(sig))
            self.show_battery_warning()
            if not self.original:
                self.append_log(tr('Tarjeta leída: {n} elementos.', n=len(self.items)))
            if result['present']:
                QTimer.singleShot(0, self.offer_recovery)
        elif job == 'saves':
            self.saves_read(result)
        elif job == 'contacts':
            msg = contacts.describe(result)
            if not result['ok']:
                for line in result.get('diag', []):
                    self.append_log(line)
            self.append_log(msg)
            (QMessageBox.information if result['ok'] else QMessageBox.warning)(self, tr('Contactos'), msg)
        elif job == 'backup':
            self.append_log(tr('Copia completa guardada en {path}', path=result))
            self.done_box(tr('Copia de seguridad hecha'), tr('Las dos lecturas coinciden.') + f'\n\n{result}', result)
        elif job == 'export':
            for p in result:
                self.append_log(tr('Exportado {path}', path=p))
            if result:
                self.done_box(tr('Exportación hecha'), '\n'.join(str(p) for p in result), result[0].parent)
        if job in ('save', 'loader', 'restore_backup'):   # only after a successful edit; failures keep everything
            gone = edit.prune_snapshots(self.snap_dir(), self.snap_keep())
            if gone:
                self.append_log(tr('Borradas {n} instantánea(s) antiguas (se conservan las {keep} últimas).',
                                   n=len(gone), keep=self.snap_keep()))
        if job == 'save':
            if result['snapshot'] is None:
                self.append_log(tr('La tarjeta ya estaba así: no había nada que grabar.'))
            else:
                what = tr('{n} bloque(s)', n=result['blocks']) + (tr(' y la SRAM') if result['sram'] else '')
                self.append_log(tr('Cambios guardados y verificados ({what}).', what=what))
                self.result_box(QMessageBox.Information, tr('Cambios guardados'),
                                        tr('La tarjeta tiene ya todos los cambios, grabados y verificados ({what}).',
                                           what=what) + '\n\n'
                                        + tr('Instantánea previa: {path}', path=result['snapshot']),
                                'save: OK')
            self.draft = None
            self.scan()
            return
        if job == 'loader':
            if result['snapshot']:
                self.result_box(QMessageBox.Information, tr('Cargador actualizado'),
                                        tr('El menú de la GBA de esta versión está grabado y verificado. Ningún juego '
                                           'se ha movido.') + '\n\n' + tr('Instantánea previa: {path}',
                                                                           path=result['snapshot']),
                                'loader: OK')
            else:
                self.append_log(tr('El cargador de la tarjeta ya es el de esta versión: no hay nada que grabar.'))
                QMessageBox.information(self, tr('Cargador al día'),
                                        tr('El cargador de la tarjeta ya es el de esta versión: no hay nada que grabar.'))
            self.scan()
            return
        elif job == 'save_export_all':
            self.append_log(tr('{n} partida(s) y la SRAM completa guardadas en {path}', n=len(result['files']),
                               path=result['folder']))
            self.done_box(tr('Partidas exportadas'),
                          tr('{n} partida(s) y la SRAM completa:', n=len(result['files'])) + '\n\n'
                          + '\n'.join('  ' + f for f in result['files']) + f'\n\n{result["folder"]}',
                          result['folder'])
        elif job == 'save_export':
            self.append_log(tr('Partida exportada: {path} ({size} bytes)', path=result['path'], size=result['size']))
            self.done_box(tr('Partida exportada'), result['path'], pathlib.Path(result['path']).parent)
        elif job == 'orig_rom':
            self.original = result['info']
            self.original['sha1'] = result['sha1']
            self.append_log(tr('ROM exportada: {path} ({size})', path=result['path'], size=human(result['size'])))
            check = ''
            if self.gameinfo.db is not None:
                g = self.gameinfo.db.by_sha1.get(result['sha1'])
                self.original['verified'] = bool(g)
                check = ('\n\n' + tr('Volcado verificado: coincide con No-Intro ({name}).', name=g['name']) if g else
                         '\n\n' + tr('El volcado no coincide con ninguna ROM conocida de No-Intro: puede ser una '
                                      'versión sin catalogar o haberse leído con errores.'))
                self.append_log(check.strip())
                self.refresh_info()
            self.done_box(tr('ROM exportada'), tr('Las dos lecturas coinciden.') + check + f'\n\n{result["path"]}',
                          pathlib.Path(result['path']).parent)
        elif job == 'orig_save_export':
            self.original = result['info']
            self.append_log(tr('Partida exportada: {path} ({size} bytes)', path=result['path'], size=result['size']))
            self.done_box(tr('Partida exportada'), result['path'], pathlib.Path(result['path']).parent)
        elif job == 'orig_save_import':
            self.original = result['info']
            self.append_log(tr('Partida de «{name}» importada y verificada.', name=result['title']))
            QMessageBox.information(self, tr('Partida importada'),
                                    tr('La partida de «{name}» está escrita y verificada.', name=result['title'])
                                    + '\n\n' + tr('La partida anterior está en {path}', path=result['snapshot']))
        elif job == 'restore':
            self.append_log(tr('Instantánea restaurada ({n} bloque(s) regrabados).', n=result['changed']))
            self.result_box(QMessageBox.Information, tr('Instantánea restaurada'),
                                    tr('La tarjeta vuelve a estar como en') + f'\n{result["folder"]}',
                                'restore snapshot: OK')
            self.scan()
            return
        elif job == 'assess':
            self.update_buttons()
            self.ask_recovery(result['note'], result['found'])
            return
        elif job == 'recover':
            self.append_log(tr('Escritura sin terminar deshecha ({label}): {n} bloque(s) regrabados.',
                               label=result['label'], n=result['changed']))
            QMessageBox.information(self, tr('Tarjeta recuperada'),
                                    tr('La tarjeta vuelve a estar como antes de: {label}.', label=result['label']))
            self.scan()
            return
        elif job == 'restore_backup':
            if not result['blocks'] and not result['sram']:
                self.append_log(tr('La tarjeta ya era igual que la copia: no se ha escrito nada.'))
                QMessageBox.information(self, tr('Copia restaurada'),
                                        tr('La tarjeta ya era igual que la copia: no se ha escrito nada.'))
            else:
                what = tr('{n} bloque(s) regrabados', n=result['blocks'])
                if result['sram']:
                    what += tr(' y la SRAM')
                self.append_log(tr('Copia completa restaurada ({what}).', what=what))
                self.result_box(QMessageBox.Information, tr('Copia restaurada'),
                                        tr('La tarjeta vuelve a estar como en') + f'\n{result["folder"]}\n\n'
                                        + tr('Instantánea previa: {path}', path=result['snapshot']),
                                'restore full backup: OK')
            self.scan()
            return
        self.update_buttons()

    def on_failed(self, job, msg):
        self.busy = False
        QTimer.singleShot(0, self._run_queued)
        self.set_progress_visible(False)
        kind = self.worker.error_kind
        # the writer itself failed (not the cart or the file): say so in the writer's card until it answers again
        stuck = {'timeout': 'stuck', 'usb': 'stuck', 'busy': 'busy', 'denied': 'denied'}.get(kind)
        if stuck or job == 'wake':
            self.writer_failed()
        if job == 'state':
            if stuck and stuck != self.state:
                self.append_log(tr('Error ({job}): {msg}', job=tr('comprobación del grabador'), msg=msg))
                self.show_state(stuck)
            self.update_buttons()
            return
        self.append_log(tr('Error ({job}): {msg}', job=job, msg=msg))
        if stuck:
            self.show_state(stuck)
        if getattr(self, 'job_auto', False):
            # the app started it by itself: the log and the card say enough, except for what keeps the writer
            # from working at all, told in a window once per plugging in
            self.update_buttons()
            if (job == 'wake' or kind == 'denied') and msg not in self.told:
                self.told.add(msg)
                box = QMessageBox(QMessageBox.Warning, tr('No se pudo completar'), msg, QMessageBox.Ok, self)
                box.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.TextSelectableByKeyboard)
                box.exec()
            return
        if job in ('rtc_read', 'rtc_set') and self.clock_dlg:
            self.clock_dlg.show_error(msg)
            self.update_buttons()
            return
        if job not in ('state',):
            if job in WRITE_JOBS + ('backup', 'recover'):
                self.result_box(QMessageBox.Warning, tr('No se pudo completar'), msg, f'{job}: failed')
            else:
                QMessageBox.warning(self, tr('No se pudo completar'), msg)
        if job == 'assess':
            self.recovery_asked = False     # not asked yet: ask the next time the cart is read
        if job in WRITE_JOBS + ('recover',) and journal.pending(self.snap_dir()):
            # part of it may be written: offer to undo it now, or once the writer answers again
            self.recovery_asked = False
            if not stuck:
                QTimer.singleShot(0, self.offer_recovery)
        self.update_buttons()

    def done_box(self, title, text, folder):
        box = QMessageBox(QMessageBox.Information, title, text, parent=self)
        open_btn = box.addButton(tr('Abrir carpeta'), QMessageBox.AcceptRole)
        box.addButton(QMessageBox.Close)
        box.exec()
        if box.clickedButton() is open_btn:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))

    def fill_table(self):
        if self.original:
            o = self.original
            self.table.setRowCount(1)
            found = self.db_entry(0)
            full = found[0]['name'] if found else o['title']
            for c, text in enumerate([o['title'], full, o['code'], human(o['size']), '0x0000000', tr('OK'), '']):
                cell = QTableWidgetItem(text)
                if c >= 2:
                    cell.setTextAlignment(Qt.AlignCenter)
                self.table.setItem(0, c, cell)
            self.table.item(0, 0).setIcon(self.swatch(item_color(1)))
            self.usage.set_parts([(o['title'], o['size'], item_color(1))])
            self.save_usage.set_parts([])
            self.show_selection_in_bar()
            self.update_placeholder()
            self.table.fit_columns()
            return
        self.table.setRowCount(len(self.items))
        for r, it in enumerate(self.items):
            gap = r > 0 and it.is_gap
            menu = tr('(cargador)') if r == 0 else (self.names[r - 1] if r - 1 < len(self.names) else '')
            if gap:
                cells = [tr('(hueco libre)'), '', '', human(it.size), f'0x{it.offset:07X}', tr('Libre'), '']
            else:
                found = self.db_entry(r) if r > 0 else None
                cells = [menu, found[0]['name'] if found else (it.title or tr('(sin título)')), it.code,
                         human(it.size), f'0x{it.offset:07X}', tr('OK') if it.header_ok else tr('Dañada'),
                         self.save_cell(r)]
            for c, text in enumerate(cells):
                cell = QTableWidgetItem(text)
                if c in (0, 1) and text:
                    cell.setToolTip(text)       # the column may be too narrow for it
                if c >= 2:
                    cell.setTextAlignment(Qt.AlignCenter)
                if c == 5 and not it.header_ok and not gap:
                    cell.setForeground(QColor(theme.c('error')))
                if c == 6 and not gap and self.entry(r) is not None and self.entry(r).kind == 'cart' \
                        and self.entry(r).save is None and self.save_states.get(self.entry(r).src_index) == 'random':
                    cell.setForeground(QColor(theme.c('error')))
                    cell.setToolTip(tr('La partida parece datos al azar: puede que se haya perdido.'))
                if gap:
                    cell.setForeground(QColor(theme.c('track_text')))
                self.table.setItem(r, c, cell)
            if not gap:
                self.table.item(r, 0).setIcon(self.swatch(item_color(r)))
            note = self.pending_note(r)
            if note:
                for c in range(self.table.columnCount()):
                    cell = self.table.item(r, c)
                    f = cell.font()
                    f.setItalic(True)
                    cell.setFont(f)
                    cell.setToolTip(((cell.toolTip() + '\n') if cell.toolTip() else '')
                                    + tr('Pendiente: {what}', what=note))
                self.table.item(r, 0).setForeground(QColor(theme.c('accent')))
        parts = []
        for r, it in enumerate(self.items):
            name = tr('(cargador)') + ' EZLoader' if r == 0 else (self.names[r - 1] if r - 1 < len(self.names) else it.title)
            parts.append((name, it.size, None if r > 0 and it.is_gap else item_color(r)))
        self.usage.set_parts(parts)
        self.save_usage.set_parts(self.save_parts(self.items, self.names,
                                                  [item_color(r) for r in range(len(self.items))]))
        self.show_selection_in_bar()
        self.update_placeholder()
        self.table.fit_columns()
        self.fill_now()

    def take_list(self, items, names):
        """A list read from the cart: the pending changes start from it, or carry on if they were made on this
        same list (the cart was read again, or taken out and put back)."""
        self.base_items, self.base_names = list(items), list(names)
        d = self.draft
        same = d is not None and [(i.offset, i.size, i.title, i.code) for i in d.base] == \
            [(i.offset, i.size, i.title, i.code) for i in items]
        if d is not None and d.pending() and not same and items:
            self.append_log(tr('La tarjeta leída no es aquella en la que se hicieron los cambios pendientes: se '
                               'descartan ({n}).', n=d.pending()))
        if not same:
            self.draft = drafts.Draft(items, names, self.cart_bytes) if items and not self.original else None
        self.refresh_view()

    def refresh_view(self, select=None):
        """Show the pending list (or the cart's list, with no draft) in the table and the usage bar."""
        d = self.draft
        if d is None:
            self.items, self.names = list(self.base_items), list(self.base_names)
        else:
            self.items, self.names = [d.loader], []
            for k, (e, off) in enumerate(zip(d.entries, d.offsets())):
                ok = e.src.header_ok if e.src is not None else True
                self.items.append(Item(off, e.size, e.title, e.code, k == len(d.entries) - 1, ok, e.units))
                self.names.append(e.name)
        self.fill_table()
        self.update_detail()
        if select is not None and 0 <= select < len(self.items):
            self.select_from_bar(select)
        n = d.pending() if d else 0
        if n:
            self.pending_label.setText(tr('{n} cambio(s) pendiente(s), sin grabar todavía. Último: {what}.', n=n,
                                          what=d.labels[-1]))
            self.pending_label.setToolTip('\n'.join(d.labels))
        self.update_buttons()

    def comparing(self):
        return self.compare_btn.isChecked() and bool(self.draft and self.draft.pending())

    def show_compare(self, on=None):
        """Show or hide the "now" list (the Comparar button), and remember it."""
        if on is not None:
            self.settings.setValue('compare_view', bool(on))
        vis = self.comparing()
        if vis != self.now_box.isVisible():
            self.now_box.setVisible(vis)
            self.will_label.setVisible(vis)
            if vis:
                h = max(self.lists_split.height(), 200)
                self.lists_split.setSizes([h // 2, h - h // 2])
        self.fill_now()

    def now_rows(self):
        """For each row of the cart's list now: the row it will be in after saving (None: it goes)."""
        where = {}
        if self.draft is not None:
            for k, e in enumerate(self.draft.entries, 1):
                if e.kind == 'cart' and not e.is_gap:
                    where[e.src_index] = k
        return where

    def fill_now(self):
        """The cart's list as read, in the "now" table: each game in the colour it has in the list above
        (same game, same colour), and what saving does to it in the tooltip."""
        if not self.now_box.isVisible() or self.draft is None:
            return
        t, items, names = self.now_table, self.base_items, self.base_names
        where = self.now_rows()
        replaced = {e.replaces[0]: e.name for e in self.draft.entries if e.kind == 'new' and e.replaces}
        t.blockSignals(True)
        t.setRowCount(len(items))
        parts = []
        for r, it in enumerate(items):
            gap = r > 0 and it.is_gap
            name = tr('(cargador)') if r == 0 else (names[r - 1] if r - 1 < len(names) else it.title)
            if gap:
                cells = [tr('(hueco libre)'), '', '', human(it.size), f'0x{it.offset:07X}', tr('Libre'), '']
            else:
                found = self.db_entry_item(it) if r > 0 else None
                st = self.save_states.get(r)
                save = '' if r == 0 or not it.save_units else human(it.save_units * saves.UNIT) + (
                    {'empty': tr(', vacía'), 'data': tr(', con datos'), 'random': tr(', al azar')}.get(st, ''))
                cells = [name, found[0]['name'] if found else (it.title or tr('(sin título)')), it.code,
                         human(it.size), f'0x{it.offset:07X}', tr('OK') if it.header_ok else tr('Dañada'), save]
            if r == 0:
                color, note = item_color(0), ''
            elif gap:
                color, note = None, ''
            elif r in where:
                k = where[r]
                color = item_color(k)
                note = '' if self.items[k].offset == it.offset else \
                    tr('Al guardar pasa a {pos} (fila {row})', pos=f'0x{self.items[k].offset:07X}', row=k)
            else:
                color = theme.c('other')
                note = tr('Al guardar lo sustituye «{name}»', name=replaced[r]) if r in replaced else \
                    tr('Al guardar se quita')
            for c, text in enumerate(cells):
                cell = QTableWidgetItem(text)
                if c >= 2:
                    cell.setTextAlignment(Qt.AlignCenter)
                if gap:
                    cell.setForeground(QColor(theme.c('track_text')))
                if note:
                    cell.setToolTip(note)
                    if r not in where:
                        f = cell.font()
                        f.setStrikeOut(True)
                        cell.setFont(f)
                        cell.setForeground(QColor(theme.c('track_text')))
                t.setItem(r, c, cell)
            if color:
                t.item(r, 0).setIcon(self.swatch(color))
            parts.append((tr('(cargador)') + ' EZLoader' if r == 0 else name, it.size, color))
        t.blockSignals(False)
        self.now_usage.set_parts(parts)
        self.now_save_usage.set_parts(self.save_parts(items, names, [c for _, _, c in parts]))
        self.now_usage.set_selected({i.row() for i in t.selectionModel().selectedRows()})
        self.now_save_usage.set_selected(self.now_usage.selected)
        t.fit_columns()

    def now_selected(self):
        """A row picked in the "now" list: the same game is selected in the list above (and the info panel
        shows it); a game that goes has no row above, so the panel shows it by itself."""
        rows = [i.row() for i in self.now_table.selectionModel().selectedRows()]
        self.now_usage.set_selected(set(rows))
        self.now_save_usage.set_selected(set(rows))
        if len(rows) != 1:
            return
        r = rows[0]
        k = 0 if r == 0 else self.now_rows().get(r)
        if k is not None:
            self.info_now = None
            if self.selected_row() != k:
                self.select_from_bar(k)
        else:
            self.info_now = r
            self.table.blockSignals(True)
            self.table.clearSelection()
            self.table.blockSignals(False)
            self.usage.set_selected(set())
            self.save_usage.set_selected(set())
            self.update_buttons()
            self.refresh_info()

    def sync_now_selection(self):
        """The row selected above, also picked out in the "now" list (its game as it is on the cart now)."""
        if not self.now_box.isVisible():
            return
        r = self.selected_row()
        e = self.entry(r) if r is not None else None
        src = 0 if r == 0 else (e.src_index if e is not None and e.kind == 'cart' and not e.is_gap else None)
        self.now_table.blockSignals(True)
        if src is None:
            self.now_table.clearSelection()
        else:
            self.now_table.selectRow(src)
            self.now_table.scrollToItem(self.now_table.item(src, 0))
        self.now_table.blockSignals(False)
        self.now_usage.set_selected(set() if src is None else {src})
        self.now_save_usage.set_selected(self.now_usage.selected)

    @staticmethod
    def save_parts(items, names, colors):
        """Parts for a saves bar: one per row of the list (empty for rows with no save), in SRAM order."""
        out = []
        for r, it in enumerate(items):
            n = 0 if r == 0 else it.save_units * saves.UNIT
            name = names[r - 1] if 0 < r <= len(names) else it.title
            out.append((name, n, None if r > 0 and it.is_gap else colors[r]))
        return out

    def update_detail(self):
        """The line under the cart's name: space and save space of the list shown (pending changes included)."""
        if self.original or not self.items:
            return
        used = sum(it.size for k, it in enumerate(self.items) if k == 0 or not it.is_gap)
        in_gaps = sum(it.size for k, it in enumerate(self.items) if k > 0 and it.is_gap)
        detail = tr('{n} elementos · {used} usados de {total} · {free} libres',
                    n=len(self.items), used=human(used), total=human(self.cart_bytes),
                    free=human(self.cart_bytes - used))
        if in_gaps:
            detail += ' ' + tr('({gaps} en huecos)', gaps=human(in_gaps))
        units = sum(it.save_units for it in self.items[1:] if not it.is_gap)
        held = sum(it.save_units for it in self.items[1:] if it.is_gap)
        detail += ' · ' + tr('partidas: {used} KB de {total} KB', used=units * 4, total=SRAM_UNITS * 4)
        if held:
            detail += ' ' + tr('({kb} KB en huecos)', kb=held * 4)
        if self.draft is not None and self.draft.pending():
            detail += ' · ' + tr('al guardar')
        self.cart_detail.setText(detail)

    def entry(self, r):
        """The draft entry shown in row r (None for the loader or without a draft)."""
        if self.draft is None or not 1 <= r <= len(self.draft.entries):
            return None
        return self.draft.entries[r - 1]

    def pending_note(self, r):
        """What will change for row r when saving, in words ('' if nothing)."""
        e = self.entry(r)
        if e is None:
            return ''
        if e.kind == 'new':
            notes = [tr('se graba al guardar')]
        else:
            notes = []
            if e.src is None and e.is_gap:
                return tr('hueco nuevo')
            if e.src is not None and e.src.offset != self.items[r].offset:
                notes.append(tr('cambia de sitio'))
            if 'name' in e.notes:
                notes.append(tr('nombre nuevo'))
        if isinstance(e.save, bytes):
            notes.append(tr('partida importada'))
        elif e.save == 'keep':
            notes.append(tr('conserva la partida anterior'))
        return ', '.join(notes)

    def undo_change(self):
        if self.draft is None or not self.draft.pending() or not self.idle():
            return
        label = self.draft.undo()
        self.append_log(tr('Deshecho: {what}.', what=label))
        self.refresh_view()

    def discard_changes(self):
        if self.draft is None or not self.draft.pending() or not self.idle():
            return
        n = self.draft.pending()
        if QMessageBox.question(self, tr('Descartar cambios'),
                                tr('¿Olvidar los {n} cambio(s) pendientes? La tarjeta no se ha tocado.', n=n)) \
                != QMessageBox.Yes:
            return
        self.draft = drafts.Draft(self.base_items, self.base_names, self.cart_bytes)
        self.append_log(tr('Cambios pendientes descartados ({n}).', n=n))
        self.refresh_view()

    def save_changes(self):
        d = self.draft
        if d is None or not d.pending() or not (self.state == 'warm' and self.idle()):
            return
        sm = d.summary()
        box = QMessageBox(QMessageBox.Question, tr('Guardar en la tarjeta'),
                          self.summary_text(sm) + '\n\n'
                          + tr('Antes se guarda una instantánea de todo lo que cambia en') + f'\n{self.snap_dir()}\n'
                          + tr('y cada bloque se verifica. No desenchufes nada mientras tanto. ¿Guardar?'),
                          QMessageBox.Yes | QMessageBox.No, self)
        box.setDefaultButton(QMessageBox.Yes)
        box.setDetailedText(tr('Lo que has hecho en la lista, paso a paso (al guardar solo cuenta el resultado):')
                            + '\n' + '\n'.join(f'{n}. {x}' for n, x in enumerate(d.labels, 1)))
        if box.exec() != QMessageBox.Yes:
            return
        pathlib.Path(self.snap_dir()).mkdir(parents=True, exist_ok=True)
        label = tr('guardar {n} cambio(s): {what}', n=d.pending(), what='; '.join(d.labels))
        if len(label) > 300:
            label = label[:297] + '…'
        self.append_log(tr('Guardando {n} cambio(s) en la tarjeta…', n=d.pending()))
        self.start('save', (d, self.snap_dir(), self.full_backup(), label), progress=True)

    @staticmethod
    def summary_text(sm):
        """Draft.summary() in words: how the cart will end up, not the steps that led there."""
        def names(xs):
            return ', '.join(f'«{x}»' for x in xs)
        lines = []
        if sm['added']:
            lines.append(tr('Se añaden ({n}): {names}', n=len(sm['added']), names=names(sm['added'])))
        for old, new in sm['replaced']:
            lines.append(tr('«{new}» sustituye a «{old}»', new=new, old=old))
        if sm['removed']:
            lines.append(tr('Se quitan ({n}): {names}', n=len(sm['removed']), names=names(sm['removed'])))
        if sm['moved']:
            lines.append(tr('Cambian de sitio {n} juego(s), con sus partidas: {names}', n=len(sm['moved']),
                            names=names(n for n, _ in sm['moved'])))
        for old, new in sm['renamed']:
            lines.append(tr('Nombre nuevo: «{old}» pasa a llamarse «{new}»', old=old, new=new))
        if sm['saves']:
            lines.append(tr('Partida importada: {names}', names=names(sm['saves'])))
        if not lines:
            lines.append(tr('La lista queda igual que está en la tarjeta.'))
        text = tr('Al guardar, la tarjeta quedará así:') + '\n\n' + '\n'.join('  • ' + x for x in lines)
        free = tr('Libre después: {free} al final', free=human(sm['free_end']))
        if sm['gaps']:
            free += tr(' y {gaps} en huecos', gaps=human(sm['gaps']))
        text += '\n\n' + free + '.'
        if sm['write']:
            text += '\n' + tr('Solo se graba lo que cambia: {size} de juegos (y la lista); el resto de la tarjeta no '
                               'se toca.', size=human(sm['write']))
        else:
            text += '\n' + tr('Ningún juego se mueve: solo se graban la lista, los nombres o las partidas.')
        return text

    def edit_draft(self, what, *args, select=None):
        """Run one draft edit; its error, if any, is shown and nothing changes."""
        before = self.draft.pending()
        try:
            out = what(*args)
        except AddGameError as e:
            QMessageBox.warning(self, tr('No se puede'), str(e))
            return None
        if self.draft.pending() == before:
            return out                  # nothing changed (same name, same place)
        self.append_log(tr('Pendiente: {what}.', what=self.draft.labels[-1]))
        self.refresh_view(select=select(out) if callable(select) else select)
        return out

    def row_dropped(self, src, ins):
        """A row dragged from row src to the place before row ins (ins = len: at the end)."""
        if self.draft is None or src < 1 or not (self.state == 'warm' and self.idle()):
            return
        ins = max(ins, 1)
        j = ins - 1 if ins > src else ins
        if j == src:
            return
        self.edit_draft(self.draft.move, src - 1, j - 1, select=lambda k: None if k is None else k + 1)

    def read_saves(self, sig):
        if self.state == 'warm' and self.idle() and sig == self.cart_sig and self.items:
            self.start('saves', sig, progress=True, auto=True)

    def saves_read(self, result):
        if result['sig'] is None or result['sig'] != self.cart_sig or not self.base_items:
            return
        self.sram = result['sram']
        self.save_states = {r: saves.save_state(self.sram, self.base_items, r)
                            for r in range(1, len(self.base_items))}
        self.fill_table()
        self.show_battery_warning()

    def show_battery_warning(self):
        flat = self.sram is not None and saves.battery_flat(self.sram)
        self.battery_warn.setStyleSheet(f'color: {theme.c("error")};')
        if flat and self.battery_warn.isHidden():
            self.append_log(self.battery_warn.text())
        self.battery_warn.setVisible(flat)

    def save_cell(self, r):
        it = self.items[r]
        if r == 0 or not it.save_units:
            return ''
        size = human(it.save_units * saves.UNIT)
        e = self.entry(r)
        if e is not None and (e.kind != 'cart' or e.save is not None):
            if isinstance(e.save, bytes):
                return tr('{size}, importada', size=size)
            if e.save == 'keep':
                return tr('{size}, la anterior', size=size)
            return tr('{size}, vacía', size=size)
        st = self.save_states.get(e.src_index if e is not None else r)
        if st == 'empty':
            return tr('{size}, vacía', size=size)
        if st == 'data':
            return tr('{size}, con datos', size=size)
        if st == 'random':
            return tr('{size}, al azar', size=size)
        return size

    def update_placeholder(self):
        if self.state != 'warm':
            text = tr('Conecta el grabador para ver la tarjeta.')
        elif self.busy and self.job == 'scan':
            text = tr('Leyendo la tarjeta…')
        else:
            text = tr('Inserta una tarjeta EZ-Flash II o un cartucho original y pulsa «Leer tarjeta».')
        self.table.set_placeholder(text)

    @staticmethod
    def swatch(color):
        pm = QPixmap(12, 12)
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing)
        p.setBrush(QColor(color))
        p.setPen(Qt.NoPen)
        p.drawEllipse(1, 1, 10, 10)
        p.end()
        return QIcon(pm)

    # --- actions -------------------------------------------------------------------------------
    def last_dir(self):
        return self.settings.value('last_dir', str(documents_dir()))

    def check_contacts(self):
        if self.state == 'warm' and self.idle():
            self.start('contacts')

    def scan(self, auto=False):
        """Read the cart. auto: started by the app itself (the writer came back, a cart went in), so a failure
        is only logged, never a dialog."""
        if self.state == 'warm' and self.idle():
            self.start('scan', auto=auto)

    def do_backup(self):
        d = QFileDialog.getExistingDirectory(self, tr('Carpeta para la copia de seguridad'), self.last_dir())
        if d:
            self.settings.setValue('last_dir', d)
            self.append_log(tr('Copia completa: 32 MB, dos lecturas comparadas (unos 6 minutos)…'))
            self.start('backup', d, progress=True)

    def _original_file_name(self, ext):
        o = self.original
        found = self.db_entry(0)
        if found:                       # the No-Intro name ("Super Mario Advance (USA, Europe).gba")
            name = gamedb.thumb_file_name(found[0]['name'])[:-4]
        else:
            name = ''.join(ch if ch.isalnum() or ch in ' -_.()' else '_' for ch in o['title']).strip() or 'juego'
            name = f'{name} ({o["code"]})'
        return str(pathlib.Path(self.last_dir()) / f'{name}.{ext}')

    def export(self):
        if self.original:
            path, _ = QFileDialog.getSaveFileName(self, tr('Guardar la ROM'), self._original_file_name('gba'),
                                                  tr('ROM de GBA') + ' (*.gba)')
            if path:
                self.settings.setValue('last_dir', str(pathlib.Path(path).parent))
                self.start('orig_rom', (dict(self.original), path), progress=True)
            return
        rows = sorted(i.row() for i in self.table.selectionModel().selectedRows())
        rows = [r for r in rows if r == 0 or (self.entry(r) is not None and self.entry(r).kind == 'cart')]
        items = [self.items[0] if r == 0 else self.entry(r).src for r in rows]
        d = QFileDialog.getExistingDirectory(self, tr('Carpeta para los juegos exportados'), self.last_dir())
        if d and items:
            self.settings.setValue('last_dir', d)
            names = {}
            for r in rows:
                found = self.db_entry(r)
                if found:               # not the clean dump: it carries the EZ-Flash header (and maybe the save patch)
                    names[items[rows.index(r)].offset] = gamedb.thumb_file_name(found[0]['name'])[:-4] + ' [EZ-Flash].gba'
            self.start('export', (items, d, names), progress=True)

    def snap_keep(self):
        return settings_dialog.get(self.settings, 'snap_keep')

    def open_settings(self):
        dlg = SettingsDialog(self, self.settings)
        if dlg.exec():
            self.append_log(tr('Ajustes guardados.'))
            self.apply_theme()
            if settings_dialog.get(self.settings, 'online_info') and self.gameinfo.db is None:
                self.gameinfo.load()
            self.refresh_info(full=True)
            self.updater.set_betas(settings_dialog.get(self.settings, 'betas'))
            self.updater.start_background(settings_dialog.get(self.settings, 'check_updates'))
            if dlg.language_changed:
                QMessageBox.information(self, tr('Idioma'), tr('El idioma cambiará la próxima vez que abras la app.'))
            self.update_buttons()

    def open_log_dir(self):
        d = self.log_dir()
        d.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(d)))

    def snap_dir(self):
        return settings_dialog.get(self.settings, 'snap_dir')

    def full_backup(self):
        return settings_dialog.get(self.settings, 'full_backup_before_edit')

    def add_game(self):
        files, _ = QFileDialog.getOpenFileNames(self, tr('Juegos de GBA para añadir'), self.last_dir(),
                                                tr('ROM de GBA') + ' (*.gba *.agb *.bin);;' + tr('Todos los archivos')
                                                + ' (*)')
        if files:
            self.settings.setValue('last_dir', str(pathlib.Path(files[0]).parent))
            self.open_add_dialog(files)

    def open_add_dialog(self, files):
        from .add_dialog import AddDialog
        dlg = AddDialog(self, files, self.items, self.gameinfo.db, self.last_dir(), self.cart_bytes)
        if not dlg.exec():
            return
        try:
            games = dlg.games()
        except (OSError, AddGameError) as e:
            QMessageBox.warning(self, tr('No se puede añadir'), str(e))
            return
        if not games or self.draft is None:
            return
        last = None
        for g in games:
            try:
                last = self.draft.add(g)
            except AddGameError as e:
                QMessageBox.warning(self, tr('No se puede añadir'), f'«{g.name}»: {e}')
                break
            self.append_log(tr('Pendiente: {what}.', what=self.draft.labels[-1]))
        self.refresh_view(select=None if last is None else last + 1)

    # --- drag and drop: ROM files onto the window open "Añadir juegos" ---------------------------------
    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls() and any(u.isLocalFile() and u.toLocalFile().lower().endswith(('.gba', '.agb', '.bin'))
                                          for u in e.mimeData().urls()):
            e.acceptProposedAction()

    def dropEvent(self, e):
        files = [u.toLocalFile() for u in e.mimeData().urls() if u.isLocalFile()]
        if not self.add_btn.isEnabled():
            QMessageBox.information(self, tr('Añadir juegos'), tr('Para añadir juegos, conecta el grabador con una '
                                                                 'tarjeta EZ-Flash II y espera a que se lea.'))
            return
        self.open_add_dialog(files)

    # --- context menu, saves, usage bar ----------------------------------------------------------
    def game_name(self, r):
        return self.names[r - 1] if 0 < r and r - 1 < len(self.names) else self.items[r].title

    def save_row(self):
        """The selected row if it is a game with a save in the SRAM, else None."""
        r = self.selected_row()
        if self.original:
            return 0 if r == 0 and self.original.get('save', True) else None
        if r is None or r == 0 or r >= len(self.items):
            return None
        it = self.items[r]
        return r if not it.is_gap and it.save_units else None

    def table_menu(self, pos):
        row = self.table.rowAt(pos.y())
        if row >= 0 and row not in [i.row() for i in self.table.selectionModel().selectedRows()]:
            self.table.selectRow(row)
        ready = self.state == 'warm' and self.idle()
        game = self.save_row()
        menu = QMenu(self)
        if row == 0 and self.items and not self.original:      # the loader's row
            menu.addAction(self.loader_act.text(), self.update_loader).setEnabled(self.loader_act.isEnabled())
            menu.addSeparator()
        a = menu.addAction(tr('Exportar partida…'), self.export_save)
        a.setEnabled(ready and game is not None)
        a = menu.addAction(tr('Importar partida…'), self.import_save)
        a.setEnabled(ready and game is not None)
        menu.addSeparator()
        r = self.selected_row()
        for text, step in ((tr('Subir'), -1), (tr('Bajar'), +1)):
            menu.addAction(text, lambda st=step: self.move_selected(st)).setEnabled(
                ready and r is not None and self.can_move(r, step))
        for a in (self.rename_act, self.replace_act):
            m = menu.addAction(a.text(), a.trigger)
            m.setShortcut(a.shortcut())             # only shown here: the window's own action handles the key
            m.setEnabled(self.change_btn.isVisibleTo(self) and self.change_btn.isEnabled())
        menu.addSeparator()
        for b, slot in ((self.export_btn, self.export), (self.remove_btn, self.remove_selected)):
            menu.addAction(b.text(), slot).setEnabled(b.isVisibleTo(self) and b.isEnabled())
        menu.exec(self.table.viewport().mapToGlobal(pos))

    def cart_clock(self):
        from .clock_dialog import ClockDialog
        self.clock_dlg = ClockDialog(self)
        self.start('rtc_read')
        self.clock_dlg.exec()
        self.clock_dlg = None

    def export_all_saves(self):
        d = QFileDialog.getExistingDirectory(self, tr('Carpeta para las partidas'), self.last_dir())
        if not d:
            return
        self.settings.setValue('last_dir', d)
        names = {}
        for r, it in enumerate(self.items):
            e = self.entry(r)
            if e is not None and e.kind == 'cart' and it.save_units:
                found = self.db_entry(r)
                names[e.src.offset] = gamedb.short_name(found[0]['name'], 80) if found else self.game_name(r)
        self.start('save_export_all', (d, names), progress=True)

    def export_save(self):
        r = self.save_row()
        if r is None:
            return
        if self.original:
            path, _ = QFileDialog.getSaveFileName(self, tr('Guardar la partida de «{name}»', name=self.original['title']),
                                                  self._original_file_name('sav'),
                                                  tr('Partida') + ' (*.sav);;' + tr('Todos los archivos') + ' (*)')
            if path:
                self.settings.setValue('last_dir', str(pathlib.Path(path).parent))
                self.start('orig_save_export', (dict(self.original), path), progress=True)
            return
        name = self.game_name(r)
        safe = ''.join(ch if ch.isalnum() or ch in ' -_.()' else '_' for ch in name).strip() or 'partida'
        path, _ = QFileDialog.getSaveFileName(self, tr('Guardar la partida de «{name}»', name=name),
                                              str(pathlib.Path(self.last_dir()) / f'{safe}.sav'),
                                              tr('Partida') + ' (*.sav);;' + tr('Todos los archivos') + ' (*)')
        if path:
            self.settings.setValue('last_dir', str(pathlib.Path(path).parent))
            e = self.entry(r)
            self.start('save_export', (e.src_index, e.src.title, path), progress=True)

    def import_save(self):
        r = self.save_row()
        if r is None:
            return
        if self.original:
            self.import_original_save()
            return
        name, it = self.game_name(r), self.items[r]
        path, _ = QFileDialog.getOpenFileName(self, tr('Partida para «{name}»', name=name), self.last_dir(),
                                              tr('Partida') + ' (*.sav *.srm *.bin);;' + tr('Todos los archivos')
                                              + ' (*)')
        if not path:
            return
        self.settings.setValue('last_dir', str(pathlib.Path(path).parent))
        size = it.save_units * saves.UNIT
        try:
            data = pathlib.Path(path).read_bytes()
            saves.fit_import(data, size)
        except (OSError, AddGameError) as e:
            QMessageBox.warning(self, tr('No se puede importar'), str(e))
            return
        if len(data) < size:
            self.append_log(tr('El archivo ({have} bytes) es menor que la partida del juego ({size} bytes): el resto '
                               'queda vacío.', have=len(data), size=size))
        self.edit_draft(self.draft.set_save, r - 1, saves.fit_import(data, size), select=r)

    def import_original_save(self):
        o = self.original
        path, _ = QFileDialog.getOpenFileName(self, tr('Partida para «{name}»', name=o['title']), self.last_dir(),
                                              tr('Partida') + ' (*.sav *.srm *.bin);;' + tr('Todos los archivos')
                                              + ' (*)')
        if not path:
            return
        self.settings.setValue('last_dir', str(pathlib.Path(path).parent))
        try:
            data = pathlib.Path(path).read_bytes()
        except OSError as e:
            QMessageBox.warning(self, tr('No se puede importar'), str(e))
            return
        msg = (tr('La partida de «{name}» que hay en el cartucho se sustituirá por', name=o['title']) + f'\n{path}\n\n'
               + tr('Antes se guarda una copia de la partida que tiene ahora en') + f'\n{self.snap_dir()}\n\n'
               + tr('¿Importar?'))
        if QMessageBox.question(self, tr('Importar partida'), msg) == QMessageBox.Yes:
            pathlib.Path(self.snap_dir()).mkdir(parents=True, exist_ok=True)
            self.append_log(tr('Importando la partida de «{name}»…', name=o['title']))
            self.start('orig_save_import', (dict(o), data, self.snap_dir()), progress=True)

    def show_selection_in_bar(self):
        self.usage.set_selected({i.row() for i in self.table.selectionModel().selectedRows()})
        self.save_usage.set_selected(self.usage.selected)
        if self.table.selectionModel().selectedRows():
            self.info_now = None
        self.sync_now_selection()
        self.refresh_info()

    # --- libretro information (gamedb.py, info_panel.py) ------------------------------------------
    def enable_online_info(self):
        self.settings.setValue('online_info', True)
        self.panel.show_message(tr('Descargando la base de datos de libretro…'))
        self.gameinfo.load()

    def db_entry_item(self, it):
        """(entry, details) for a list item (a game), or None."""
        db = self.gameinfo.db
        g = db.by_code(it.code) if db is not None else None
        return (g, db.details(g)) if g else None

    def db_entry(self, row):
        """(entry, details) for a table row, or None."""
        db = self.gameinfo.db
        if db is None:
            return None
        if self.original:
            o = self.original
            g = db.by_sha1.get(o.get('sha1', '')) or db.by_code(o['code'], o['size'])
        elif 0 < row < len(self.items) and not self.items[row].is_gap:
            g = db.by_code(self.items[row].code)
        else:
            return None
        return (g, db.details(g)) if g else None

    def refresh_info(self, full=False):
        if full:
            self.fill_table()           # full names in the table once the database is there
            return
        if not settings_dialog.get(self.settings, 'online_info'):
            self.panel.show_off()
            return
        if self.gameinfo.db is None:
            self.panel.show_message(tr('Descargando la base de datos de libretro…') if self.gameinfo.loading else
                                    tr('No se ha podido descargar la base de datos de libretro: {e}',
                                       e=self.gameinfo.error or '?'))
            return
        rows = sorted(i.row() for i in self.table.selectionModel().selectedRows())
        if not rows and self.info_now is not None and self.now_box.isVisible() \
                and 0 < self.info_now < len(self.base_items) and not self.base_items[self.info_now].is_gap:
            it = self.base_items[self.info_now]
            found = self.db_entry_item(it)
            if found:
                self.panel.show_game(found[0], found[1], None)
            else:
                self.panel.show_message(tr('libretro no tiene ningún juego con el código {code}.', code=it.code))
            return
        if len(rows) != 1:
            self.panel.show_message(tr('Selecciona un juego para ver su carátula y sus datos.'))
            return
        r = rows[0]
        found = self.db_entry(r)
        if found:
            verified = self.original.get('verified') if self.original else None
            self.panel.show_game(found[0], found[1], verified)
        elif self.original or (0 < r < len(self.items) and not self.items[r].is_gap):
            code = self.original['code'] if self.original else self.items[r].code
            self.panel.show_message(tr('libretro no tiene ningún juego con el código {code}.', code=code))
        else:
            self.panel.show_message(tr('Selecciona un juego para ver su carátula y sus datos.'))

    def select_from_bar(self, index):
        if index < 0:
            self.table.clearSelection()
        else:
            self.table.selectRow(index)
            self.table.scrollToItem(self.table.item(index, 0))

    def selected_row(self):
        rows = [i.row() for i in self.table.selectionModel().selectedRows()]
        return rows[0] if len(rows) == 1 else None

    def remove_selected(self):
        r = self.selected_row()
        if r is None or r == 0 or self.entry(r) is None or self.entry(r).is_gap:
            return
        self.edit_draft(self.draft.remove, r - 1, select=r)

    def move_selected(self, step):
        r = self.selected_row()
        if r is None or not (self.state == 'warm' and self.idle()) or not self.can_move(r, step) or self.original:
            return
        self.edit_draft(self.draft.move, r - 1, r - 1 + step, select=lambda k: None if k is None else k + 1)

    def rename_selected(self):
        r = self.selected_row()
        if r is None or self.entry(r) is None or self.entry(r).is_gap or self.original \
                or not (self.state == 'warm' and self.idle()):
            return
        name, ok = QInputDialog.getText(self, tr('Renombrar'),
                                        tr('Nombre en el menú de la GBA (hasta 30 letras sin acentos):'),
                                        text=self.game_name(r))
        if ok:
            self.edit_draft(self.draft.rename, r - 1, name, select=r)

    def replace_selected(self):
        r = self.selected_row()
        e = self.entry(r) if r is not None else None
        if e is None or e.is_gap or not (self.state == 'warm' and self.idle()):
            return
        old = e.name
        path, _ = QFileDialog.getOpenFileName(self, tr('Juego que sustituye a «{name}»', name=old), self.last_dir(),
                                              tr('ROM de GBA') + ' (*.gba *.agb *.bin);;' + tr('Todos los archivos')
                                              + ' (*)')
        if not path:
            return
        self.settings.setValue('last_dir', str(pathlib.Path(path).parent))
        from .add_dialog import Candidate
        try:
            cand = Candidate(path, self.gameinfo.db)
        except OSError as ex:
            QMessageBox.warning(self, tr('Sustituir'), str(ex))
            return
        if cand.error:
            QMessageBox.warning(self, tr('Sustituir'), cand.error)
            return
        name, ok = QInputDialog.getText(self, tr('Sustituir'), tr('Nombre en el menú de la GBA:'), text=cand.name)
        if not ok:
            return
        cand.name = name
        game = cand.prepared()
        keep_save = False
        if game.image[0xBA] and e.units:
            if game.code == e.code:
                ask = tr('Es el mismo juego ({code}). ¿Conservar la partida de «{old}»?', code=game.code, old=old)
                default = QMessageBox.Yes
            else:
                ask = tr('¿Conservar la partida de «{old}» para «{name}»? Normalmente no: es de otro juego y se '
                         'empieza con la partida vacía.', old=old, name=game.name)
                default = QMessageBox.No
            ans = QMessageBox.question(self, tr('Sustituir'), ask,
                                       QMessageBox.Yes | QMessageBox.No | QMessageBox.Cancel, default)
            if ans == QMessageBox.Cancel:
                return
            keep_save = ans == QMessageBox.Yes
        self.edit_draft(self.draft.replace, r - 1, game, keep_save, select=r)

    def compact(self):
        if self.draft is not None:
            self.edit_draft(self.draft.compact)

    def update_loader(self):
        msg = (tr('Se grabará en la tarjeta el menú de la GBA que trae esta versión de la app, en el mismo sitio '
                  'que el actual: ningún juego ni partida se mueve.') + '\n\n'
               + tr('Antes se guarda una instantánea de lo que cambia en') + f'\n{self.snap_dir()}\n'
               + tr('Si la tarjeta tiene el EZLoader original, se guarda además una copia de él. ¿Seguir?'))
        if QMessageBox.question(self, tr('Actualizar el cargador'), msg) == QMessageBox.Yes:
            pathlib.Path(self.snap_dir()).mkdir(parents=True, exist_ok=True)
            self.append_log(tr('Actualizando el cargador de la tarjeta…'))
            self.start('loader', self.snap_dir(), progress=True)

    def restore(self):
        d = QFileDialog.getExistingDirectory(self, tr('Instantánea a restaurar'), self.snap_dir())
        if not d:
            return
        try:
            label, nblocks, has_sram = edit.describe_snapshot(d)
        except (OSError, ValueError, KeyError):
            QMessageBox.warning(self, tr('Restaurar'), tr('Esa carpeta no es una instantánea de esta app.'))
            return
        what = tr('{n} bloque(s) y la SRAM', n=nblocks) if has_sram else tr('{n} bloque(s)', n=nblocks)
        msg = (tr('Se restaurará la instantánea') + f'\n{d}\n({label}: {what}).\n\n'
               + tr('Los bloques que difieran se borran y se regraban. ¿Seguir?'))
        if QMessageBox.question(self, tr('Restaurar instantánea'), msg) == QMessageBox.Yes:
            self.append_log(tr('Restaurando {path}…', path=d))
            self.start('restore', d, progress=True)

    def restore_backup(self):
        d = QFileDialog.getExistingDirectory(self, tr('Copia completa a restaurar'), self.last_dir())
        if not d:
            return
        try:
            image, sram, games = edit.load_backup(d, self.cart_bytes, EZCart.SRAM_BYTES)
        except (OSError, ValueError, AddGameError) as e:
            QMessageBox.warning(self, tr('Restaurar'), str(e))
            return
        what = human(len(image)) + (tr(', {n} juego(s)', n=games) if games is not None else '')
        what += tr(' y la SRAM') if sram is not None else tr(', sin SRAM')
        msg = (tr('Se restaurará la copia completa') + f'\n{d}\n({what}).\n\n'
               + tr('Primero se compara la tarjeta con la copia (unos 3 minutos) y se guarda una instantánea de lo '
                    'que vaya a cambiar. Después se borran y se regraban solo los bloques que difieran. '
                    'Lo que haya ahora en la tarjeta y no esté en la copia se perderá (queda en la instantánea). '
                    '¿Seguir?'))
        if QMessageBox.question(self, tr('Restaurar copia completa'), msg) == QMessageBox.Yes:
            self.settings.setValue('last_dir', d)
            self.append_log(tr('Restaurando la copia completa {path}…', path=d))
            self.start('restore_backup', (d, self.snap_dir()), progress=True)

    def choose_firmware(self):
        path, _ = QFileDialog.getOpenFileName(
            self, tr('ZIP de EZClient o ezwinit.sys'), str(downloads_dir()),
            'EZClient (*.zip ezwinit.sys);;' + tr('Todos los archivos') + ' (*)')
        if not path:
            return
        try:
            recs = firmware.extract(path)
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, tr('Firmware no encontrado'), str(e))
            return
        firmware.save(recs)
        self.append_log(tr('Firmware extraído ({n} bytes) y guardado en {path}', n=sum(len(d) for _, d in recs),
                           path=firmware.stored_path()))
        self.state = None
        self.poll_state()

    def install_driver(self):
        """WinUSB for both identities of the writer in one go (one UAC prompt, a few seconds): the installed
        app's driver/ezdriver.ps1. Running from source there is none: Zadig's website instead."""
        if not winusb_driver.script():
            QDesktopServices.openUrl(QUrl('https://zadig.akeo.ie/'))
            return
        job = winusb_driver.Elevated('-Install')
        try:
            if not job.start(int(self.winId())):
                return                              # the user said No to the UAC prompt
        except OSError as e:
            QMessageBox.warning(self, tr('Instalar driver USB'), str(e))
            return
        self.driver_job = job
        self.driver_btn.setEnabled(False)
        self.driver_btn.setText(tr('Instalando el driver…'))
        self.driver_timer = QTimer(self, interval=300, timeout=self.driver_poll)
        self.driver_timer.start()

    def driver_poll(self):
        code = self.driver_job.poll()
        if code is None:
            return
        self.driver_timer.stop()
        self.driver_job = None
        self.driver_btn.setEnabled(True)
        self.driver_btn.setText(tr('Instalar driver USB…'))
        if code:
            log = winusb_driver.log_path()
            try:
                detail = '\n'.join(log.read_text(encoding='utf-8-sig', errors='replace').splitlines()[-8:])
            except OSError:
                detail = ''
            QMessageBox.warning(self, tr('Instalar driver USB'),
                                tr('No se ha podido instalar el driver USB (código {code}).', code=code)
                                + (f'\n\n{detail}' if detail else '') + f'\n\n{log}')
        self.state = None
        self.poll_state()

    def about(self):
        from .about_dialog import AboutDialog
        AboutDialog(self, check_updates=lambda: self.updater.check(True)).exec()

    def closeEvent(self, e):
        if self.draft is not None and self.draft.pending():
            ans = QMessageBox.question(self, tr('Cambios sin guardar'),
                                       tr('Hay {n} cambio(s) pendientes sin grabar en la tarjeta. Si sales, se pierden. '
                                          '¿Salir igualmente?', n=self.draft.pending()))
            if ans != QMessageBox.Yes:
                e.ignore()
                return
        self.poll.stop()
        self.worker.cancel()
        self.thread.quit()
        # a job stops at its next check (after the current 1 MiB read: ~5 s with the original firmware)
        self.thread.wait(10000)
        super().closeEvent(e)


APP_ICON = pathlib.Path(__file__).resolve().parent / 'icon.png'


def main():
    from .i18n import set_language
    set_language(settings_dialog.get(paths.settings(), 'language'))
    if sys.platform == 'win32':
        # its own taskbar identity: otherwise Windows groups the window with python(w).exe and its icon
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID('tinaut1986.EZFlash2Writer')
        except (AttributeError, OSError):
            pass
    app = QApplication(sys.argv)
    app.setApplicationName('EZ-Flash II Writer')
    # one window at a time: two would fight over the writer. A second start brings the first one forward.
    from PySide6.QtNetwork import QLocalServer, QLocalSocket
    server_name = 'EZFlash2Writer-' + (os.environ.get('USERNAME') or os.environ.get('USER') or 'user')
    probe = QLocalSocket()
    probe.connectToServer(server_name)
    if probe.waitForConnected(300):
        probe.write(b'show')
        probe.waitForBytesWritten(300)
        probe.disconnectFromServer()
        return
    QLocalServer.removeServer(server_name)      # left over by a window that crashed
    server = QLocalServer()
    server.listen(server_name)
    app.setWindowIcon(QIcon(str(APP_ICON)))
    s = paths.settings()
    theme.apply(app, settings_dialog.get(s, 'theme'), settings_dialog.get(s, 'accent'))
    w = MainWindow()
    # "Automático" follows the system's light/dark mode while the app is open
    app.styleHints().colorSchemeChanged.connect(lambda _: w.apply_theme())

    def bring_forward():
        conn = server.nextPendingConnection()
        if conn:
            conn.close()
        if w.isMinimized():
            w.showNormal()
        w.raise_()
        w.activateWindow()
    server.newConnection.connect(bring_forward)
    w.show()
    sys.exit(app.exec())


if __name__ == '__main__':
    main()
