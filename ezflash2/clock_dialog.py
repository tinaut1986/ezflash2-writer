"""The "Reloj de la tarjeta" window: the cart's clock (rtc.py) read through the window's worker, and set to the
PC's time with one click."""
import datetime

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QPushButton, QVBoxLayout

from . import rtc
from .i18n import tr


class ClockDialog(QDialog):
    def __init__(self, window):
        super().__init__(window)
        self.window_ = window
        self.setWindowTitle(tr('Reloj de la tarjeta'))
        self.setMinimumWidth(460)
        v = QVBoxLayout(self)
        self.time = QLabel('…', objectName='title')
        self.time.setAlignment(Qt.AlignCenter)
        self.detail = QLabel(objectName='muted')
        self.detail.setWordWrap(True)
        v.addWidget(self.time)
        v.addWidget(self.detail)
        v.addWidget(QLabel(tr('Los juegos con reloj (como Pokémon Rubí, Zafiro y Esmeralda) usan esta hora. Al '
                              'ponerla en hora también se borra el aviso de «pila agotada» del reloj.'),
                           objectName='muted', wordWrap=True))
        row = QHBoxLayout()
        self.read_btn = QPushButton(tr('Leer otra vez'), clicked=lambda: self.window_.start('rtc_read'))
        self.set_btn = QPushButton(tr('Poner la hora del PC'), objectName='primary',
                                   clicked=lambda: self.window_.start('rtc_set', datetime.datetime.now()))
        row.addWidget(self.read_btn)
        row.addStretch(1)
        row.addWidget(QPushButton(tr('Cerrar'), clicked=self.accept))
        row.addWidget(self.set_btn)
        v.addLayout(row)
        self.busy(True)

    def busy(self, on):
        self.read_btn.setEnabled(not on)
        self.set_btn.setEnabled(not on and getattr(self, 'has_clock', False))
        if on:
            self.detail.setText(tr('Leyendo el reloj…'))

    def show_result(self, r):
        self.has_clock = r['when'] is not None or r['status'] not in (0x00, 0xFF)
        if r['when'] is None:
            self.time.setText('—')
            self.detail.setText(tr('Este cartucho no tiene reloj, o el reloj no da una fecha válida '
                                   '(datos {raw}).', raw=r['raw']) if not self.has_clock else
                                tr('El reloj no da una fecha válida (datos {raw}): pulsa «Poner la hora del PC».',
                                   raw=r['raw']))
        else:
            when = r['when']
            self.time.setText(when.strftime('%d/%m/%Y  %H:%M:%S'))
            off = (when - r['pc']).total_seconds()
            text = tr('Hora del PC al leerla: {pc} (diferencia: {d}).', pc=r['pc'].strftime('%H:%M:%S'),
                      d=_human_offset(off))
            if r['status'] & rtc.STATUS_POWER_LOST:
                text += '\n' + tr('El reloj perdió la corriente en algún momento (los juegos dirán que la pila '
                                  'se ha agotado): ponlo en hora para quitar el aviso.')
            if r.get('just_set'):
                text = tr('Reloj puesto en hora.') + '\n' + text
            self.detail.setText(text)
        self.busy(False)
        self.adjustSize()

    def show_error(self, msg):
        self.time.setText('—')
        self.detail.setText(msg)
        self.busy(False)
        self.adjustSize()


def _human_offset(seconds):
    s = abs(int(round(seconds)))
    if s < 2:
        return tr('ninguna')
    sign = '+' if seconds > 0 else '−'
    if s < 120:
        return f'{sign}{s} s'
    if s < 7200:
        return f'{sign}{s // 60} min'
    if s < 3 * 86400:
        return f'{sign}{s // 3600} h'
    return f'{sign}{s // 86400} ' + tr('días')
