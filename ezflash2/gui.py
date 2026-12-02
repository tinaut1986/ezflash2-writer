"""EZ-Flash II Writer: desktop app (PySide6).

All USB work runs in one worker thread; the UI polls the writer state while idle.
"""
import html
import os
import pathlib
import sys
import time
import traceback
from collections import deque

import usb.core
import usb.util

from PySide6.QtCore import Qt, QObject, QThread, Signal, Slot, QTimer, QSettings, QUrl
from PySide6.QtCore import QRectF
from PySide6.QtGui import (QAction, QColor, QDesktopServices, QFont, QIcon, QPainter, QPainterPath,
                           QPalette, QPixmap)
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QFileDialog, QFrame, QHBoxLayout, QHeaderView, QLabel, QMainWindow, QMenu,
    QInputDialog, QMessageBox, QSizePolicy, QPlainTextEdit, QProgressBar, QPushButton, QSplitter, QTableWidget, QTableWidgetItem,
    QToolTip, QVBoxLayout, QWidget,
)

from . import __version__, contacts, firmware, usbdev
from .i18n import tr
from . import addgame, edit
from .addgame import AddGameError
from .backup import BackupError, backup, export_items
from .flash import FlashError
from . import remove, settings_dialog
from .settings_dialog import SettingsDialog
from .cart import EZCart, MIB, items_from_image
from . import gaps, original, own_loader, saves, theme
from .flash import ERASE
from .paths import documents_dir, downloads_dir

CART_BYTES = 32 * MIB  # 256 Mbit EZ-Flash II

STATE_TEXT = {
    'absent': ('Grabador no conectado', 'Conecta el grabador EZ-Writer por USB.', '#7a7f87'),
    'cold': ('Grabador sin firmware', 'Cargando el firmware…', '#d9a441'),
    'cold-nofirmware': ('Falta el firmware', 'Indica el ZIP de EZClient o el archivo ezwinit.sys (solo una vez).',
                        '#d9a441'),
    'cold-nodriver': ('Sin driver USB', 'Instala WinUSB para el dispositivo 0547:2131 con Zadig.', '#d9534f'),
    'warm-nodriver': ('Sin driver USB', 'Instala WinUSB para el dispositivo 0548:1005 («EZ-Writer fujitsu» o «EZ-Writer open firmware») con Zadig.',
                      '#d9534f'),
    'warm': ('Grabador listo', '', '#3fb950'),
}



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

    def __init__(self, total):
        super().__init__()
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
            if k in self.selected:
                r = QRectF(x + 0.5, y - self.PAD + 1.5, max(pw - self.GAP, 2), self.HEIGHT + 2 * self.PAD - 3)
                p.drawRoundedRect(r, 3, 3)
        p.end()

    def _index_at(self, x):
        for k, (rx, pw, _, _, _) in enumerate(self._rects()):
            if rx <= x < rx + pw:
                return k
        return -1

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self.part_clicked.emit(self._index_at(e.position().x()))

    def mouseMoveEvent(self, e):
        x = e.position().x()
        self.setCursor(Qt.PointingHandCursor if self._index_at(x) >= 0 else Qt.ArrowCursor)
        for rx, pw, name, size, color in self._rects():
            if rx <= x < rx + pw:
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


class Worker(QObject):
    """Runs one job at a time on its own thread."""
    progress = Signal(object, object, str)
    finished = Signal(str, object)      # job name, result
    failed = Signal(str, str)           # job name, message
    log = Signal(str)

    def __init__(self):
        super().__init__()
        self._cancel = False

    def cancel(self):
        # Called from the GUI thread on purpose: a queued call would wait behind the running job.
        self._cancel = True

    @Slot(str, object)
    def run(self, job, arg):
        self._cancel = False
        try:
            result = getattr(self, 'job_' + job)(arg)
            self.finished.emit(job, result)
        except (BackupError, AddGameError, FlashError) as e:
            self.failed.emit(job, str(e))
        except usb.core.USBTimeoutError:
            self.log.emit(traceback.format_exc())
            self.failed.emit(job, tr('El grabador ha dejado de responder. Desenchúfalo, espera unos segundos y vuelve '
                                     'a enchufarlo. Si estabas escribiendo, comprueba la tarjeta y, si hace falta, '
                                     'usa «Restaurar instantánea…».'))
        except usb.core.USBError as e:
            if getattr(e, 'errno', None) == 13 or 'Access denied' in str(e):
                self.failed.emit(job, tr('El grabador lo está usando otro programa (¿otra ventana de esta app?). '
                                         'Ciérralo y vuelve a intentarlo.'))
            else:
                self.log.emit(traceback.format_exc())
                self.failed.emit(job, tr('Error de USB: {e}', e=e))
        except Exception as e:  # noqa: BLE001
            self.log.emit(traceback.format_exc())
            self.failed.emit(job, f'{type(e).__name__}: {e}')

    def _prog(self, done, total, phase):
        self.progress.emit(int(done), int(total), phase)

    # jobs ----------------------------------------------------------------------------------
    def job_state(self, _):
        return usbdev.state()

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
        with EZCart() as c:
            if not c.present:
                if c.original:
                    info = dict(c.original, size=original.rom_size(c.w))
                    return {'present': False, 'items': [], 'original': info}
                return {'present': False, 'items': []}
            items = c.items()
            return {'present': True, 'items': items, 'names': c.menu_names(len(items) - 1)}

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
            return backup(out_dir, CART_BYTES, progress=self._prog, cancelled=lambda: self._cancel, cart=c)
        finally:
            c.close()

    def job_export(self, arg):
        items, out_dir = arg
        c = EZCart()
        c.present = c.open()
        try:
            self._precheck(c)
            return export_items(items, out_dir, progress=self._prog, cancelled=lambda: self._cancel, cart=c)
        finally:
            c.close()

    install_own_loader = False      # set by the window from the settings before each job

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

    def _install_own_loader(self, c, snap_dir):
        """Put the project's loader in place of the EZLoader (item 0) before an edit, if the setting asks for
        it. No game moves. Called after the optional full backup; never by a restore."""
        if not self.install_own_loader:
            return
        items = c.items()
        if not items or own_loader.is_current(c.read, items[0]):
            return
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

    def _full_backup(self, c, snap_dir):
        self.log.emit(tr('Copia completa antes del cambio (ajuste activado)…'))
        out = backup(snap_dir, CART_BYTES, progress=self._prog, cancelled=lambda: self._cancel, cart=c)
        self.log.emit(tr('Copia completa guardada en {path}', path=out))

    def job_add(self, arg):
        game, snap_dir, full = arg
        c = self._open_for_write()
        try:
            if full:
                self._full_backup(c, snap_dir)
            self._install_own_loader(c, snap_dir)
            items = c.items()
            pw = addgame.password_table(c)
            gp = gaps.plan_add(c.read, items, game, pw)
            if gp is not None:
                # into the free gap where it fits best: only the blocks it covers and the loader's tables
                blocks = gp.blocks()
                snap = edit.snapshot(c, blocks, snap_dir, tr('antes de añadir {name}', name=game.name),
                                     with_sram=gp.sram_clear is not None)
                self.log.emit(tr('Instantánea de {n} bloque(s) en {path}', n=len(blocks), path=snap))
                gaps.apply(c, gp, progress=self._prog)
                if not any(it.offset == gp.offset and it.title == game.title for it in c.items()):
                    raise FlashError(tr('El enlace en la lista no se ha verificado.'))
                return {'name': game.name, 'offset': gp.offset, 'snapshot': snap}
            p = addgame.plan(c, game, items)
            snap = edit.snapshot(c, addgame.touched_blocks(p), snap_dir, tr('antes de añadir {name}', name=game.name))
            self.log.emit(tr('Instantánea de {n} bloque(s) en {path}', n=len(addgame.touched_blocks(p)), path=snap))
            addgame.append(c, game, items, progress=self._prog)
            return {'name': game.name, 'offset': p.start, 'snapshot': snap}
        finally:
            c.close()

    def job_remove(self, arg):
        """The game becomes a free gap: nothing after it moves (Compactar closes gaps later)."""
        index, title, snap_dir, full = arg
        c = self._open_for_write()
        try:
            if full:
                self._full_backup(c, snap_dir)
            self._install_own_loader(c, snap_dir)
            items = c.items()
            if not 1 <= index < len(items) or items[index].title != title:
                raise BackupError(tr('La lista de la tarjeta ha cambiado; vuelve a leerla.'))
            p = gaps.plan_remove(c.read, items, index, addgame.password_table(c))
            blocks = p.blocks()
            snap = edit.snapshot(c, blocks, snap_dir, tr('antes de quitar {name}', name=title))
            self.log.emit(tr('Instantánea de {n} bloque(s) en {path}', n=len(blocks), path=snap))
            gaps.apply(c, p, progress=self._prog)
            return {'title': title, 'snapshot': snap, 'blocks': len(blocks), 'sram': False}
        finally:
            c.close()

    def job_compact(self, arg):
        """Close every free gap by moving the games after it (and their saves) towards the start."""
        snap_dir, full = arg
        c = self._open_for_write()
        try:
            if full:
                self._full_backup(c, snap_dir)
            self._install_own_loader(c, snap_dir)
            items = c.items()
            if not any(it.is_gap for it in items[1:]):
                raise BackupError(tr('No hay huecos que compactar.'))
            old_end = items[-1].offset + items[-1].size
            region_end = (old_end + ERASE - 1) // ERASE * ERASE
            # read everything that may move, twice, in 1 MiB pieces
            image = bytearray()
            for n in (1, 2):
                buf = bytearray()
                for off in range(0, region_end, MIB):
                    if self._cancel:
                        raise BackupError(tr('Cancelado. No se ha escrito nada.'))
                    buf += c.read(off, min(MIB, region_end - off))
                    self._prog((n - 1) * region_end + len(buf), 2 * region_end, tr('Leyendo ({n}/2)', n=n))
                if n == 1:
                    image = buf
                elif buf != image:
                    raise BackupError(tr('La tarjeta no se ha leído igual dos veces; no se ha escrito nada.'))
            image = bytes(image)
            sram = c.read_sram()
            if sram != c.read_sram():
                raise BackupError(tr('La SRAM no se ha leído igual dos veces; no se ha escrito nada.'))
            # remove every gap with the moving remove, the last one first, all in memory
            pw = addgame.password_table(c)
            new, new_sram, cur = image, sram, items
            for k in [k for k, it in enumerate(items) if k >= 1 and it.is_gap][::-1]:
                r = remove.compose(new, cur, k, pw, new_sram)
                new = r.image
                new_sram = r.sram if r.sram is not None else new_sram
                cur = items_from_image(new + b'\xff' * 256)
            res = remove.RemoveResult(new, region_end, new_sram if new_sram != sram else None, None)
            blocks = remove.changed_blocks(image, res.image)
            snap = edit.snapshot_from_image(image, blocks, snap_dir, tr('antes de compactar'),
                                            sram if res.sram is not None else None)
            self.log.emit(tr('Instantánea de {n} bloque(s) y la SRAM en {path}', n=len(blocks), path=snap))
            remove.apply(c, image, res, progress=self._prog)
            return {'snapshot': snap, 'blocks': len(blocks), 'sram': res.sram is not None,
                    'freed': sum(it.size for it in items[1:] if it.is_gap)}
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

    def job_save_import(self, arg):
        index, title, data, snap_dir = arg
        c = self._open_for_write()
        try:
            items = self._check_item(c, index, title)
            off, size = saves.save_area(items, index)
            data = saves.fit_import(data, size)
            snap = edit.snapshot(c, [], snap_dir, tr('antes de importar la partida de {name}', name=title),
                                 with_sram=True, progress=self._prog)
            self.log.emit(tr('Instantánea de la SRAM en {path}', path=snap))
            c.write_sram(off, data, progress=self._prog)    # checked against the whole SRAM before and after
            return {'title': title, 'snapshot': snap, 'size': size}
        finally:
            c.close()

    # --- original (retail) carts ---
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
        self._save_types[(info['code'], info['complement'], info['title'])] = (info['save'], info['lib'])
        return {'path': path, 'size': len(rom), 'info': info}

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
        c = self._open_for_write()
        try:
            return {'changed': edit.restore_snapshot(c, folder, progress=self._prog), 'folder': folder}
        finally:
            c.close()


class MainWindow(QMainWindow):
    request = Signal(str, object)

    def __init__(self):
        super().__init__()
        self.setWindowTitle(f'EZ-Flash II Writer {__version__}')
        self.resize(900, 620)
        self.settings = QSettings('EZFlash2Writer', 'app')
        self.busy = False
        self.job = None
        self._queued = None
        self.state = None
        self.items = []
        self.names = []
        self.original = None            # header info of an original (retail) cart in the writer

        self.thread = QThread(self)
        self.worker = Worker()
        self.worker.moveToThread(self.thread)
        self.request.connect(self.worker.run)
        self.worker.progress.connect(self.on_progress)
        self.worker.finished.connect(self.on_finished)
        self.worker.failed.connect(self.on_failed)
        self.worker.log.connect(self.append_log)
        self.thread.start()

        self._build()
        from .update_dialog import Updater
        self.updater = Updater(self, settings_dialog.get(self.settings, 'language'),
                               settings_dialog.get(self.settings, 'betas'), self.idle)
        self.updater.start_background(settings_dialog.get(self.settings, 'check_updates'))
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
        self.zadig_btn = QPushButton(tr('Instalar driver USB…') if bundled_zadig() else tr('Abrir web de Zadig'),
                                     clicked=self.install_driver)
        row.addWidget(self.dot)
        row.addLayout(txt, 1)
        row.addWidget(self.fw_btn)
        row.addWidget(self.zadig_btn)
        dl.addLayout(row)
        outer.addWidget(dev)

        # cart card
        cart, cl = self._card()
        head = QHBoxLayout()
        cv = QVBoxLayout()
        self.cart_title = QLabel(tr('Tarjeta'), objectName='title')
        self.cart_detail = QLabel(tr('Sin leer'), objectName='muted')
        cv.addWidget(self.cart_title)
        cv.addWidget(self.cart_detail)
        head.addLayout(cv, 1)
        # the everyday actions; the occasional ones go in the Herramientas menu
        self.scan_btn = QPushButton(tr('Leer tarjeta'), clicked=self.scan)
        tools = QMenu(self)
        tools.setToolTipsVisible(True)
        self.backup_act = tools.addAction(tr('Copia de seguridad completa…'), self.do_backup)
        self.restore_act = tools.addAction(tr('Restaurar instantánea…'), self.restore)
        tools.addSeparator()
        self.compact_act = tools.addAction(tr('Compactar…'), self.compact)
        self.compact_act.setToolTip(tr('Junta los juegos para que los huecos libres queden al final'))
        self.contacts_act = tools.addAction(tr('Comprobar contactos'), self.check_contacts)
        tools.addSeparator()
        tools.addAction(tr('Abrir la carpeta de instantáneas'),
                        lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.snap_dir()))))
        self.tools_btn = QPushButton(tr('Herramientas'))
        self.tools_btn.setMenu(tools)
        self.add_btn = QPushButton(tr('Añadir juego…'), objectName='primary', clicked=self.add_game)
        for b in (self.scan_btn, self.tools_btn, self.add_btn):
            head.addWidget(b)
        cl.addLayout(head)
        self.usage = UsageBar(CART_BYTES)
        cl.addWidget(self.usage)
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
        self.sel_buttons = (self.export_btn, self.save_export_btn, self.save_import_btn, self.remove_btn)
        for b in self.sel_buttons:
            sel.addWidget(b)
        sel_row.setMinimumHeight(self.remove_btn.sizeHint().height())
        cl.addWidget(sel_row)
        self.table = ListTable(0, 6)
        self.table.setHorizontalHeaderLabels([tr('Nombre en el menú'), tr('Título'), tr('Código'), tr('Tamaño'),
                                              tr('Posición'), tr('Cabecera')])
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        for i in range(1, 6):
            self.table.horizontalHeader().setSectionResizeMode(i, QHeaderView.ResizeToContents)
        self.table.verticalHeader().hide()
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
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
        split = QSplitter(Qt.Vertical)
        split.addWidget(self.table)
        split.addWidget(self.log)
        split.setSizes([400, 120])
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
        self.snap_label = QLabel('', objectName='muted')
        self.statusBar().addWidget(self.snap_label)
        self.menuBar().addAction(QAction(tr('Ajustes…'), self, triggered=self.open_settings))
        about = QAction(tr('Acerca de'), self, triggered=self.about)
        self.menuBar().addAction(about)
        self.update_buttons()

    def apply_theme(self):
        """Apply the theme from the settings now (after Ajustes, or when the system changes mode)."""
        theme.apply(QApplication.instance(), settings_dialog.get(self.settings, 'theme'),
                    settings_dialog.get(self.settings, 'accent'))
        self.fill_table()               # the colour dots are drawn per theme
        self.usage.update()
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

    def update_buttons(self):
        ready = self.state == 'warm' and self.idle()   # the 1.5 s state poll must not blink the buttons
        self.scan_btn.setEnabled(ready)
        self.tools_btn.setEnabled(ready)
        self.contacts_act.setEnabled(ready)
        self.backup_act.setEnabled(ready and not self.original)
        self.restore_act.setEnabled(ready and not self.original)
        self.compact_act.setEnabled(ready and any(it.is_gap for it in self.items[1:]))
        self.add_btn.setEnabled(ready and len(self.items) >= 1)
        self.update_selection_bar(ready)
        n = len(edit.list_snapshots(self.snap_dir()))
        self.snap_label.setText(tr('Instantáneas: {n} de {keep} como máximo · {path}', n=n, keep=self.snap_keep(),
                                   path=self.snap_dir()))
        self.update_placeholder()
        self.fw_btn.setVisible(self.state == 'cold-nofirmware')
        self.zadig_btn.setVisible(bool(self.state and self.state.endswith('nodriver')))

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
                text = (f'<b>{html.escape(self.game_name(r))}</b> · {html.escape(it.title)} {html.escape(it.code)}'
                        f' · {human(it.size)}')
                if it.save_units:
                    text += ' · ' + tr('partida de {size}', size=human(it.save_units * saves.UNIT))
                    show |= {self.save_export_btn, self.save_import_btn}
                show |= {self.export_btn, self.remove_btn}
        self.sel_label.setText(text)
        self.export_btn.setText(tr('Exportar ROMs…') if len(rows) > 1 else tr('Exportar ROM…'))
        for b in self.sel_buttons:
            b.setVisible(b in show)
            b.setEnabled(ready)

    def show_state(self, st):
        changed = st != self.state
        self.state = st
        title, detail, color = STATE_TEXT.get(st, (st, '', '#7a7f87'))
        title, detail = tr(title), (tr(detail) if detail else '')
        self.dev_title.setText(title)
        self.dev_detail.setText(detail or tr('EZ-Writer (USTC / «EZ-Writer fujitsu») conectado.'))
        self.dev_detail.setToolTip(self.dev_detail.text())
        self.dot.setStyleSheet(f'color: {color};')
        if changed:
            self.append_log(tr('Estado del grabador: {state}.', state=title))
            if st != 'warm':
                self.items = []
                self.original = None
                self.fill_table()
                self.cart_detail.setText(tr('Sin leer'))
        self.update_buttons()
        self.update_placeholder()
        if changed and st == 'warm':
            self.scan()

    # --- jobs ----------------------------------------------------------------------------------
    def idle(self):
        """No job the user can see: nothing running, or only the background state poll."""
        return not self.busy or self.job == 'state'

    def _run_queued(self):
        if self._queued and not self.busy:
            job, arg, progress = self._queued
            self._queued = None
            self.start(job, arg, progress)

    def start(self, job, arg=None, progress=False):
        if self.busy and self.job == 'state' and job != 'state':
            # a click during the background poll: run it as soon as the poll is done
            self._queued = (job, arg, progress)
            return
        self.busy = True
        self.job = job
        self.worker.install_own_loader = settings_dialog.get(self.settings, 'own_loader')
        self.set_progress_visible(progress)
        self.bar.setValue(0)
        self.bar.setFormat('')
        self.cancel_btn.setEnabled(True)
        self._rate = deque()            # (time, bytes done) over the last few seconds
        self.update_buttons()
        self.request.emit(job, arg)

    def poll_state(self):
        if not self.busy and not self._queued:
            self.start('state')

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
        if job == 'state':
            if result == 'cold':
                self.show_state('cold')
                self.start('wake', settings_dialog.get(self.settings, 'firmware'))
                return
            self.show_state(result)
        elif job == 'wake':
            self.show_state(result)
        elif job == 'scan':
            self.items = result['items']
            self.names = result.get('names', [])
            self.original = result.get('original')
            self.fill_table()
            if self.original:
                o = self.original
                self.cart_title.setText(tr('Cartucho original'))
                self.cart_detail.setText(f'{o["title"]} ({o["code"]}) · ' + tr('ROM de {size}', size=human(o['size'])))
                self.append_log(tr('Cartucho original: {title} ({code}), ROM de {size}.', title=o['title'],
                                   code=o['code'], size=human(o['size'])))
                self.table.selectRow(0)
            elif not result['present']:
                self.cart_title.setText(tr('Tarjeta'))
                self.cart_detail.setText(tr('No responde como una EZ-Flash II. ¿Está bien insertada? '
                                            'Si se lee mal, limpia los contactos con alcohol isopropílico.'))
            else:
                used = sum(it.size for k, it in enumerate(self.items) if k == 0 or not it.is_gap)
                in_gaps = sum(it.size for k, it in enumerate(self.items) if k > 0 and it.is_gap)
                self.cart_title.setText('EZ-Flash II · 256 Mbit')
                detail = tr('{n} elementos · {used} usados de {total} · {free} libres',
                            n=len(self.items), used=human(used), total=human(CART_BYTES),
                            free=human(CART_BYTES - used))
                if in_gaps:
                    detail += ' ' + tr('({gaps} en huecos)', gaps=human(in_gaps))
                self.cart_detail.setText(detail)
            if not self.original:
                self.append_log(tr('Tarjeta leída: {n} elementos.', n=len(self.items)))
        elif job == 'contacts':
            msg = contacts.describe(result)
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
        if job in ('add', 'remove', 'compact', 'save_import'):   # only after a successful edit; failures keep everything
            gone = edit.prune_snapshots(self.snap_dir(), self.snap_keep())
            if gone:
                self.append_log(tr('Borradas {n} instantánea(s) antiguas (se conservan las {keep} últimas).',
                                   n=len(gone), keep=self.snap_keep()))
        if job == 'add':
            self.append_log(tr('«{name}» añadido en {offset} y verificado.', name=result['name'],
                               offset=f'0x{result["offset"]:07X}'))
            QMessageBox.information(self, tr('Juego añadido'),
                                    tr('«{name}» está grabado, verificado y enlazado en la lista.', name=result['name'])
                                    + '\n\n' + tr('Instantánea previa: {path}', path=result['snapshot']))
            self.scan()
            return
        elif job == 'remove':
            self.append_log(tr('«{name}» quitado ({n} bloques regrabados).', name=result['title'],
                               n=result['blocks']))
            QMessageBox.information(self, tr('Juego quitado'),
                                    tr('«{name}» ya no está en la lista. Todo verificado.', name=result['title'])
                                    + '\n\n' + tr('Instantánea previa: {path}', path=result['snapshot']))
            self.scan()
            return
        elif job == 'compact':
            extra = (' ' + tr('Las partidas de los juegos siguientes se han desplazado.')) if result['sram'] else ''
            self.append_log(tr('Tarjeta compactada: {size} libres más al final ({n} bloques regrabados).',
                               size=human(result['freed']), n=result['blocks']) + extra)
            QMessageBox.information(self, tr('Tarjeta compactada'),
                                    tr('Los huecos libres están ahora al final de la tarjeta. Todo verificado.')
                                    + extra + '\n\n' + tr('Instantánea previa: {path}', path=result['snapshot']))
            self.scan()
            return
        elif job == 'save_export':
            self.append_log(tr('Partida exportada: {path} ({size} bytes)', path=result['path'], size=result['size']))
            self.done_box(tr('Partida exportada'), result['path'], pathlib.Path(result['path']).parent)
        elif job == 'save_import':
            self.append_log(tr('Partida de «{name}» importada y verificada.', name=result['title']))
            QMessageBox.information(self, tr('Partida importada'),
                                    tr('La partida de «{name}» está escrita y verificada.', name=result['title'])
                                    + '\n\n' + tr('Instantánea previa: {path}', path=result['snapshot']))
        elif job == 'orig_rom':
            self.original = result['info']
            self.append_log(tr('ROM exportada: {path} ({size})', path=result['path'], size=human(result['size'])))
            self.done_box(tr('ROM exportada'), tr('Las dos lecturas coinciden.') + f'\n\n{result["path"]}',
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
            QMessageBox.information(self, tr('Instantánea restaurada'),
                                    tr('La tarjeta vuelve a estar como en') + f'\n{result["folder"]}')
            self.scan()
            return
        self.update_buttons()

    def on_failed(self, job, msg):
        self.busy = False
        QTimer.singleShot(0, self._run_queued)
        self.set_progress_visible(False)
        self.append_log(tr('Error ({job}): {msg}', job=job, msg=msg))
        if job not in ('state',):
            QMessageBox.warning(self, tr('No se pudo completar'), msg)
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
            for c, text in enumerate([o['title'], o['title'], o['code'], human(o['size']), '0x0000000', tr('OK')]):
                cell = QTableWidgetItem(text)
                if c >= 2:
                    cell.setTextAlignment(Qt.AlignCenter)
                self.table.setItem(0, c, cell)
            self.table.item(0, 0).setIcon(self.swatch(item_color(1)))
            self.usage.set_parts([(o['title'], o['size'], item_color(1))])
            self.show_selection_in_bar()
            self.update_placeholder()
            return
        self.table.setRowCount(len(self.items))
        for r, it in enumerate(self.items):
            gap = r > 0 and it.is_gap
            menu = tr('(cargador)') if r == 0 else (self.names[r - 1] if r - 1 < len(self.names) else '')
            if gap:
                cells = [tr('(hueco libre)'), '', '', human(it.size), f'0x{it.offset:07X}', tr('Libre')]
            else:
                cells = [menu, it.title or tr('(sin título)'), it.code, human(it.size), f'0x{it.offset:07X}',
                         tr('OK') if it.header_ok else tr('Dañada')]
            for c, text in enumerate(cells):
                cell = QTableWidgetItem(text)
                if c >= 2:
                    cell.setTextAlignment(Qt.AlignCenter)
                if c == 5 and not it.header_ok and not gap:
                    cell.setForeground(QColor(theme.c('error')))
                if gap:
                    cell.setForeground(QColor(theme.c('track_text')))
                self.table.setItem(r, c, cell)
            if not gap:
                self.table.item(r, 0).setIcon(self.swatch(item_color(r)))
        parts = []
        for r, it in enumerate(self.items):
            name = tr('(cargador)') + ' EZLoader' if r == 0 else (self.names[r - 1] if r - 1 < len(self.names) else it.title)
            parts.append((name, it.size, None if r > 0 and it.is_gap else item_color(r)))
        self.usage.set_parts(parts)
        self.show_selection_in_bar()
        self.update_placeholder()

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

    def scan(self):
        if self.state == 'warm' and self.idle():
            self.start('scan')

    def do_backup(self):
        d = QFileDialog.getExistingDirectory(self, tr('Carpeta para la copia de seguridad'), self.last_dir())
        if d:
            self.settings.setValue('last_dir', d)
            self.append_log(tr('Copia completa: 32 MB, dos lecturas comparadas (unos 6 minutos)…'))
            self.start('backup', d, progress=True)

    def _original_file_name(self, ext):
        o = self.original
        name = ''.join(ch if ch.isalnum() or ch in ' -_.()' else '_' for ch in o['title']).strip() or 'juego'
        return str(pathlib.Path(self.last_dir()) / f'{name} ({o["code"]}).{ext}')

    def export(self):
        if self.original:
            path, _ = QFileDialog.getSaveFileName(self, tr('Guardar la ROM'), self._original_file_name('gba'),
                                                  tr('ROM de GBA') + ' (*.gba)')
            if path:
                self.settings.setValue('last_dir', str(pathlib.Path(path).parent))
                self.start('orig_rom', (dict(self.original), path), progress=True)
            return
        rows = sorted(i.row() for i in self.table.selectionModel().selectedRows())
        items = [self.items[r] for r in rows if r == 0 or not self.items[r].is_gap]
        d = QFileDialog.getExistingDirectory(self, tr('Carpeta para los juegos exportados'), self.last_dir())
        if d and items:
            self.settings.setValue('last_dir', d)
            self.start('export', (items, d), progress=True)

    def snap_keep(self):
        return settings_dialog.get(self.settings, 'snap_keep')

    def open_settings(self):
        dlg = SettingsDialog(self, self.settings)
        if dlg.exec():
            self.append_log(tr('Ajustes guardados.'))
            self.apply_theme()
            self.updater.set_betas(settings_dialog.get(self.settings, 'betas'))
            self.updater.start_background(settings_dialog.get(self.settings, 'check_updates'))
            if dlg.language_changed:
                QMessageBox.information(self, tr('Idioma'), tr('El idioma cambiará la próxima vez que abras la app.'))
            self.update_buttons()

    def snap_dir(self):
        return settings_dialog.get(self.settings, 'snap_dir')

    def full_backup(self):
        return settings_dialog.get(self.settings, 'full_backup_before_edit')

    def add_game(self):
        path, _ = QFileDialog.getOpenFileName(self, tr('Juego de GBA para añadir'), self.last_dir(),
                                              tr('ROM de GBA') + ' (*.gba *.agb *.bin);;' + tr('Todos los archivos')
                                              + ' (*)')
        if not path:
            return
        self.settings.setValue('last_dir', str(pathlib.Path(path).parent))
        try:
            rom = pathlib.Path(path).read_bytes()
            game = addgame.prepare(rom, '')
        except (OSError, AddGameError) as e:
            QMessageBox.warning(self, tr('No se puede añadir'), str(e))
            return
        default = game.title.title() if game.title else pathlib.Path(path).stem
        name, ok = QInputDialog.getText(self, tr('Nombre en el menú'),
                                        tr('Nombre que verás en el menú (letras sin acentos, máx. 30):'),
                                        text=default[:30])
        if not ok:
            return
        game = addgame.prepare(rom, name)
        size, units = len(game.image), game.image[0xBA]
        holes = [it for it in self.items[1:] if it.is_gap]
        fits = [it for it in holes if it.size >= size and it.save_units >= units]
        end_free = CART_BYTES - (self.items[-1].offset + self.items[-1].size) if self.items else 0
        if fits:
            gap = min(fits, key=lambda it: it.size)
            where = tr('Se colocará en un hueco libre de {size} (en {offset}):', size=human(gap.size),
                       offset=f'0x{gap.offset:07X}')
        elif end_free >= size:
            try:
                addgame.check_save_space(sum(it.save_units for it in self.items[1:]), units)
            except AddGameError as e:
                QMessageBox.warning(self, tr('No cabe'), str(e))
                return
            where = tr('Se añadirá al final de la lista:')
        else:
            text = tr('Necesita {need} y quedan {free}.', need=human(size), free=human(end_free))
            if end_free + sum(it.size for it in holes) >= size:
                text += '\n\n' + tr('Hay sitio sumando los huecos libres: usa «Compactar» para juntarlos al final.')
            QMessageBox.warning(self, tr('No cabe'), text)
            return
        msg = (where + '\n\n'
               + f'  {game.name}\n  {game.title} {game.code} · {human(len(game.image))} · '
               + tr('partida: {save}', save=tr(game.save))
               + (' ' + tr('(adaptada para guardar en la SRAM de la tarjeta)') if game.patched else '') + '\n\n'
               + tr('Antes se guarda una instantánea de los bloques que se tocan en') + f'\n{self.snap_dir()}\n\n'
               + tr('¿Grabar?'))
        if QMessageBox.question(self, tr('Añadir juego'), msg) == QMessageBox.Yes:
            pathlib.Path(self.snap_dir()).mkdir(parents=True, exist_ok=True)
            self.append_log(tr('Añadiendo «{name}» ({size})…', name=game.name, size=human(len(game.image))))
            self.start('add', (game, self.snap_dir(), self.full_backup()), progress=True)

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
        a = menu.addAction(tr('Exportar partida…'), self.export_save)
        a.setEnabled(ready and game is not None)
        a = menu.addAction(tr('Importar partida…'), self.import_save)
        a.setEnabled(ready and game is not None)
        menu.addSeparator()
        for b, slot in ((self.export_btn, self.export), (self.remove_btn, self.remove_selected)):
            menu.addAction(b.text(), slot).setEnabled(b.isVisibleTo(self) and b.isEnabled())
        menu.exec(self.table.viewport().mapToGlobal(pos))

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
            self.start('save_export', (r, self.items[r].title, path), progress=True)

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
        note = ''
        if len(data) < size:
            note = tr('El archivo ({have} bytes) es menor que la partida del juego ({size} bytes): el resto queda '
                      'vacío.', have=len(data), size=size) + '\n\n'
        msg = (tr('La partida de «{name}» que hay en la tarjeta se sustituirá por', name=name) + f'\n{path}\n\n' + note
               + tr('Antes se guarda una instantánea de la SRAM en') + f'\n{self.snap_dir()}\n\n'
               + tr('¿Importar?'))
        if QMessageBox.question(self, tr('Importar partida'), msg) == QMessageBox.Yes:
            pathlib.Path(self.snap_dir()).mkdir(parents=True, exist_ok=True)
            self.append_log(tr('Importando la partida de «{name}»…', name=name))
            self.start('save_import', (r, it.title, data, self.snap_dir()), progress=True)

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
        if r is None or r == 0:
            return
        it = self.items[r]
        if it.is_gap:
            return
        name = self.names[r - 1] if r - 1 < len(self.names) else it.title
        if any(not x.is_gap for x in self.items[r + 1:]):
            detail = tr('Su espacio ({size}) quedará como hueco libre: los juegos de detrás y sus partidas no se '
                        'mueven. El hueco se usará al añadir un juego que quepa, o «Compactar» lo pasa al final.',
                        size=human(it.size))
        else:
            detail = tr('Es el último de la lista: solo se actualiza la lista.')
        msg = (tr('Se quitará de la tarjeta:') + f'\n\n  {name}  ({it.title} {it.code}, {human(it.size)})\n\n{detail}\n\n'
               + tr('Antes se guarda una instantánea de los bloques que cambian en') + f'\n{self.snap_dir()}\n'
               + tr('y cada bloque se verifica. No desenchufes nada mientras tanto. ¿Quitar?'))
        if QMessageBox.question(self, tr('Quitar juego'), msg) == QMessageBox.Yes:
            pathlib.Path(self.snap_dir()).mkdir(parents=True, exist_ok=True)
            self.append_log(tr('Quitando «{name}»…', name=name))
            self.start('remove', (r, it.title, self.snap_dir(), self.full_backup()), progress=True)

    def compact(self):
        holes = [it for it in self.items[1:] if it.is_gap]
        if not holes:
            return
        first = min(it.offset for it in holes)
        end = self.items[-1].offset + self.items[-1].size
        moved = sum(it.size for it in self.items[1:] if not it.is_gap and it.offset > first)
        msg = (tr('Se juntarán los juegos para que los {n} hueco(s) libres ({size}) queden al final de la tarjeta.',
                  n=len(holes), size=human(sum(it.size for it in holes))) + '\n\n'
               + tr('Hay que mover {moved} de juegos y sus partidas. Se lee todo lo que va hasta {end} dos veces y '
                    'se regraban los bloques que cambian; puede tardar varios minutos.', moved=human(moved),
                    end=human(end)) + '\n\n'
               + tr('Antes se guarda una instantánea de todo lo que cambia (y de la SRAM) en') + f'\n{self.snap_dir()}\n'
               + tr('y cada bloque se verifica. No desenchufes nada mientras tanto. ¿Compactar?'))
        if QMessageBox.question(self, tr('Compactar la tarjeta'), msg) == QMessageBox.Yes:
            pathlib.Path(self.snap_dir()).mkdir(parents=True, exist_ok=True)
            self.append_log(tr('Compactando la tarjeta…'))
            self.start('compact', (self.snap_dir(), self.full_backup()), progress=True)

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
        zadig = bundled_zadig()
        if not zadig:
            QDesktopServices.openUrl(QUrl('https://zadig.akeo.ie/'))
            return
        QMessageBox.information(self, tr('Instalar driver USB'), tr(
            'Se abre Zadig (pedirá permiso de administrador). Elige en la lista «EZ-Writer» (o el dispositivo '
            '0547:2131 / 0548:1005), deja WinUSB y pulsa «Install Driver». Si el grabador aún no tiene firmware, '
            'después habrá que hacerlo otra vez para el dispositivo que aparece al cargarlo.'))
        try:
            os.startfile(str(zadig), cwd=str(zadig.parent))  # cwd: Zadig reads zadig.ini from there
        except OSError as e:
            QMessageBox.warning(self, tr('Instalar driver USB'), str(e))

    def about(self):
        QMessageBox.about(self, tr('Acerca de'), (
            f'<b>EZ-Flash II Writer {__version__}</b><br>'
            + tr('Sustituto moderno de EZClient para el grabador USB de la EZ-Flash II.') + '<br><br>'
            + tr('Protocolo reconstruido del firmware y de EZClient; secuencia de detección de Free EZ Tool (GPLv2).')))

    def closeEvent(self, e):
        self.poll.stop()
        self.worker.cancel()
        self.thread.quit()
        # a job stops at its next check (after the current 1 MiB read: ~5 s with the original firmware)
        self.thread.wait(10000)
        super().closeEvent(e)


APP_ICON = pathlib.Path(__file__).resolve().parent / 'icon.png'


def bundled_zadig():
    """Zadig as the Windows installer puts it next to the app (driver/zadig.exe), or None."""
    if sys.platform != 'win32' or not getattr(sys, 'frozen', False):
        return None
    p = pathlib.Path(sys.executable).resolve().parent / 'driver' / 'zadig.exe'
    return p if p.is_file() else None


def main():
    from .i18n import set_language
    set_language(settings_dialog.get(QSettings('EZFlash2Writer', 'app'), 'language'))
    if sys.platform == 'win32':
        # its own taskbar identity: otherwise Windows groups the window with python(w).exe and its icon
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID('tinaut1986.EZFlash2Writer')
        except (AttributeError, OSError):
            pass
    app = QApplication(sys.argv)
    app.setApplicationName('EZ-Flash II Writer')
    app.setWindowIcon(QIcon(str(APP_ICON)))
    s = QSettings('EZFlash2Writer', 'app')
    theme.apply(app, settings_dialog.get(s, 'theme'), settings_dialog.get(s, 'accent'))
    w = MainWindow()
    # "Automático" follows the system's light/dark mode while the app is open
    app.styleHints().colorSchemeChanged.connect(lambda _: w.apply_theme())
    w.show()
    sys.exit(app.exec())


if __name__ == '__main__':
    main()
