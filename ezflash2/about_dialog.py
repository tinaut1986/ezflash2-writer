"""The "Acerca de" window: version, author, project page, credits for third-party material."""
import pathlib
import platform

import PySide6
from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices, QPixmap
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QPushButton, QVBoxLayout

from . import __version__, CHANNEL
from .i18n import tr

AUTHOR = 'Tinaut1986'
PROJECT = 'https://github.com/tinaut1986/ezflash2-writer'
ISSUES = PROJECT + '/issues/new'
# the shared Discord server of the owner's projects: an invite to #welcome and one that opens #bug-reports
DISCORD = 'https://discord.gg/WHzTK4CCxG'
DISCORD_BUGS = 'https://discord.gg/ckujDh2XED'
ICON = pathlib.Path(__file__).resolve().parent / 'icon.png'


def _link(url, text):
    return f'<a href="{url}">{text}</a>'


class AboutDialog(QDialog):
    def __init__(self, parent, check_updates=None):
        super().__init__(parent)
        self.setWindowTitle(tr('Acerca de'))
        self.setMinimumWidth(560)
        v = QVBoxLayout(self)
        v.setSpacing(12)

        head = QHBoxLayout()
        head.setSpacing(16)
        logo = QLabel()
        logo.setPixmap(QPixmap(str(ICON)).scaled(88, 88, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        logo.setAlignment(Qt.AlignTop)
        head.addWidget(logo)
        channel = {'release': tr('estable'), 'beta': tr('beta'), 'dev': tr('desde el código fuente')}.get(CHANNEL, CHANNEL)
        text = QLabel(
            f'<span style="font-size:15pt; font-weight:600">EZ-Flash II Writer</span><br>'
            f'{tr("Versión {v}", v=__version__)} ({channel})<br><br>'
            + tr('Sustituto moderno de EZClient para el grabador USB de la EZ-Flash II: graba juegos en la '
                 'EZ-Flash II y lee y escribe cartuchos originales de Game Boy Advance (ROM y partidas).')
            + f'<br><br>© 2026 {AUTHOR} · ' + tr('Licencia MIT') + f' · {_link(PROJECT, "github.com/tinaut1986/ezflash2-writer")}')
        text.setWordWrap(True)
        text.setOpenExternalLinks(True)
        text.setTextFormat(Qt.RichText)
        head.addWidget(text, 1)
        v.addLayout(head)

        credits = [
            tr('Protocolo del grabador reconstruido a partir de su firmware y de EZClient; {tool} sirvió para '
               'confirmarlo.', tool=_link('https://freezetool.sourceforge.net/', 'Free EZ Tool') + ' (J. Panczyk)'),
            tr('Nombres, datos y carátulas de los juegos: {db} y {thumbs} (opcional, se descargan de GitHub).',
               db=_link('https://github.com/libretro/libretro-database', 'libretro-database'),
               thumbs=_link('https://github.com/libretro-thumbnails/Nintendo_-_Game_Boy_Advance', 'libretro-thumbnails')),
            tr('Driver USB en Windows: WinUSB, instalado con {libwdi} (LGPLv3; su wdi-simple, sin cambios en el '
               'código).', libwdi=_link('https://github.com/pbatard/libwdi', 'libwdi')),
            tr('Interfaz: {qt} (LGPLv3). USB: {pyusb} y {libusb} (LGPL).',
               qt=_link('https://doc.qt.io/qtforpython/', 'Qt for Python'),
               pyusb=_link('https://github.com/pyusb/pyusb', 'pyusb'), libusb=_link('https://libusb.info/', 'libusb')),
            tr('Fuentes del menú de la GBA: DejaVu (licencia de Bitstream Vera).'),
        ]
        box = QLabel('<b>' + tr('Créditos') + '</b><ul style="margin-left:-20px">'
                     + ''.join(f'<li>{c}</li>' for c in credits) + '</ul>'
                     + '<span style="color:gray">'
                     + tr('Game Boy Advance es una marca de Nintendo. Este proyecto no está afiliado a Nintendo ni a '
                          'EZ-Flash. El firmware original de EZClient no se distribuye: la app lo saca de tu copia.')
                     + '</span>')
        box.setWordWrap(True)
        box.setOpenExternalLinks(True)
        box.setTextFormat(Qt.RichText)
        v.addWidget(box)

        tech = QLabel(f'Python {platform.python_version()} · Qt {PySide6.__version__} · '
                      f'{platform.system()} {platform.release()}', objectName='muted')
        tech.setTextInteractionFlags(Qt.TextSelectableByMouse)
        v.addWidget(tech)

        row = QHBoxLayout()
        row.addWidget(QPushButton(tr('Página del proyecto'), clicked=lambda: QDesktopServices.openUrl(QUrl(PROJECT))))
        if check_updates:
            row.addWidget(QPushButton(tr('Buscar actualizaciones'), clicked=check_updates))
        row.addStretch(1)
        close = QPushButton(tr('Cerrar'), objectName='primary', clicked=self.accept)
        close.setDefault(True)
        row.addWidget(close)
        v.addLayout(row)
