"""Settings window (modal). Values live in paths.settings() (QSettings; settings.ini in a portable copy)."""
import pathlib

from PySide6.QtCore import QSettings, Qt
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit,
    QPushButton, QSpinBox, QTabWidget, QVBoxLayout, QWidget,
)

from . import __version__, CHANNEL, firmware, theme
from . import paths
from .paths import downloads_dir
from .i18n import LANGUAGES, system_language, tr
DEFAULTS = {
    'language': None,           # not set yet: the system's language (i18n.system_language)
    'auto_read': True,          # read the cart by itself when one goes in or comes out
    'online_info': False,       # box art and game data from libretro (gamedb.py): asks the network, so opt-in
    'theme': 'system',          # system | dark | light (theme.py)
    'accent': 'blue',
    'snap_keep': 10,
    'full_backup_before_edit': False,
    'check_updates': True,
    'betas': False,
    # the open firmware (issue #1, checked on hardware with tools/fw_check.py and tools/fw_write_test.py)
    'firmware': 'open',
    # replace the EZLoader with the project's own loader (loader/) the next time the cart is written
    'own_loader': True,
}


def default_snap_dir():
    return str(paths.default_snap_dir())


def get(settings, key):
    if key == 'snap_dir':
        return settings.value('snap_dir', default_snap_dir())
    if key == 'language':
        return settings.value('language', None) or system_language()
    v = settings.value(key, DEFAULTS[key])
    d = DEFAULTS[key]
    if isinstance(d, bool):
        return v in (True, 'true', '1', 1)
    if isinstance(d, int):
        return int(v)
    return v


def _left(widget):
    box = QWidget()
    h = QHBoxLayout(box)
    h.setContentsMargins(0, 0, 0, 0)
    h.addWidget(widget)
    h.addStretch(1)
    return box


def _hint(text):
    lab = QLabel(text, objectName='muted')
    lab.setWordWrap(True)
    return lab


class SettingsDialog(QDialog):
    def __init__(self, parent, settings: QSettings):
        super().__init__(parent)
        self.settings = settings
        self.language_changed = False
        self.setWindowTitle(tr('Ajustes'))
        self.setModal(True)
        self.setMinimumWidth(560)
        tabs = QTabWidget()
        tabs.addTab(self._general(), tr('General'))
        tabs.addTab(self._safety(), tr('Seguridad'))
        tabs.addTab(self._updates(), tr('Actualizaciones'))
        tabs.addTab(self._advanced(), tr('Avanzado'))
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Save).setText(tr('Guardar'))
        buttons.button(QDialogButtonBox.Save).setObjectName('primary')
        buttons.button(QDialogButtonBox.Cancel).setText(tr('Cancelar'))
        buttons.accepted.connect(self.save)
        buttons.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addWidget(tabs)
        lay.addWidget(buttons)

    # --- tabs ------------------------------------------------------------------------------------
    def _general(self):
        w = QWidget()
        f = QFormLayout(w)
        f.setLabelAlignment(Qt.AlignRight)
        self.lang = QComboBox()
        for code, name in LANGUAGES:
            self.lang.addItem(name, code)
        self.lang.setCurrentIndex(max(0, self.lang.findData(get(self.settings, 'language'))))
        f.addRow(tr('Idioma'), self.lang)
        self.theme = QComboBox()
        for code, name in (('system', tr('Automático (como el sistema)')), ('dark', tr('Oscuro')), ('light', tr('Claro'))):
            self.theme.addItem(name, code)
        self.theme.setCurrentIndex(max(0, self.theme.findData(get(self.settings, 'theme'))))
        f.addRow(tr('Tema'), _left(self.theme))
        self.accent = QComboBox()
        for code, name in (('blue', tr('Azul')), ('green', tr('Verde')), ('violet', tr('Violeta')),
                           ('orange', tr('Naranja'))):
            self.accent.addItem(name, code)
        self.accent.setCurrentIndex(max(0, self.accent.findData(get(self.settings, 'accent'))))
        f.addRow(tr('Color de acento'), _left(self.accent))
        self.auto_read = QCheckBox(tr('Leer la tarjeta sola al meterla o sacarla'))
        self.auto_read.setChecked(get(self.settings, 'auto_read'))
        f.addRow('', self.auto_read)
        self.online_info = QCheckBox(tr('Carátulas e información de los juegos (libretro, se descargan de GitHub)'))
        self.online_info.setChecked(get(self.settings, 'online_info'))
        f.addRow('', self.online_info)
        # preview while choosing; Cancelar puts the saved theme back
        self.theme.currentIndexChanged.connect(self._preview_theme)
        self.accent.currentIndexChanged.connect(self._preview_theme)

        row = QHBoxLayout()
        self.snap_dir = QLineEdit(get(self.settings, 'snap_dir'))
        browse = QPushButton(tr('Elegir…'), clicked=self._pick_snap_dir)
        row.addWidget(self.snap_dir, 1)
        row.addWidget(browse)
        f.addRow(tr('Carpeta de instantáneas'), row)
        self.snap_keep = QSpinBox(minimum=1, maximum=1000, value=get(self.settings, 'snap_keep'))
        f.addRow(tr('Instantáneas a conservar'), self.snap_keep)
        f.addRow('', _hint(tr('Antes de cada cambio se guarda una instantánea de lo que se va a tocar. Tras cada '
                              'cambio que sale bien se borran las más antiguas; si algo falla, no se borra nada.')))
        return w

    def _safety(self):
        w = QWidget()
        v = QVBoxLayout(w)
        self.full_backup = QCheckBox(tr('Hacer una copia completa (flash y partidas) antes de cada cambio'))
        self.full_backup.setChecked(get(self.settings, 'full_backup_before_edit'))
        v.addWidget(self.full_backup)
        v.addWidget(_hint(tr('Además de la instantánea, guarda los 32 MB de la tarjeta y la SRAM en la carpeta de '
                             'instantáneas antes de añadir o quitar juegos. Tarda unos 6 minutos más.')))
        v.addSpacing(12)
        always = QCheckBox(tr('Comprobar los contactos antes de cada lectura o escritura'))
        always.setChecked(True)
        always.setEnabled(False)
        v.addWidget(always)
        v.addWidget(_hint(tr('Siempre activo: con un falso contacto, la tarjeta se lee o se escribe desde otra '
                             'posición.')))
        v.addStretch(1)
        return w

    def _updates(self):
        w = QWidget()
        f = QFormLayout(w)
        channel = {'release': tr('estable'), 'beta': tr('beta'), 'dev': tr('desde el código fuente')}.get(CHANNEL, CHANNEL)
        f.addRow(tr('Versión instalada'), QLabel(f'{__version__} ({channel})'))
        self.check_updates = QCheckBox(tr('Buscar actualizaciones al iniciar (y cada 6 horas)'))
        self.check_updates.setChecked(get(self.settings, 'check_updates'))
        f.addRow('', self.check_updates)
        self.betas = QCheckBox(tr('Recibir también las versiones beta'))
        self.betas.setChecked(get(self.settings, 'betas'))
        f.addRow('', self.betas)
        now = QPushButton(tr('Buscar ahora'), clicked=self._check_now)
        f.addRow('', _left(now))
        f.addRow('', _hint(tr('En Windows (instalador) y Linux (AppImage) la versión nueva se descarga sola y se '
                              'instala al pulsar «Reiniciar e instalar». En macOS y en la copia portable de Windows solo se avisa '
                              'y se abre su página.')))
        return w

    def _check_now(self):
        upd = getattr(self.parent(), 'updater', None)
        if upd:
            upd.set_betas(self.betas.isChecked())
            upd.check(True)

    def _advanced(self):
        w = QWidget()
        f = QFormLayout(w)
        self.fw_kind = QComboBox()
        self.fw_kind.addItem(tr('Propio (incluido en la app)'), 'open')
        self.fw_kind.addItem(tr('Original de EZClient'), 'original')
        self.fw_kind.setCurrentIndex(max(0, self.fw_kind.findData(get(self.settings, 'firmware'))))
        f.addRow(tr('Firmware del grabador'), _left(self.fw_kind))
        f.addRow('', _hint(tr('El propio lee de una vez toda la tarjeta y borra sin que el PC tenga que esperar; '
                              'aún está en pruebas. El cambio se aplica la próxima vez que enchufes el grabador.')))
        self.own_loader = QCheckBox(tr('Usar el cargador propio en la GBA'))
        self.own_loader.setChecked(get(self.settings, 'own_loader'))
        f.addRow(tr('Cargador de la tarjeta'), self.own_loader)
        f.addRow('', _hint(tr('La próxima vez que se grabe algo en la tarjeta, el EZLoader se sustituye por el cargador '
                              'de este proyecto, que no muestra los huecos libres. Ningún juego se mueve; antes se '
                              'guarda una copia del EZLoader y una instantánea para poder volver a ponerlo.')))
        recs = firmware.load_stored()
        where = str(firmware.stored_path()) if firmware.stored_path().is_file() else tr('copia del proyecto (fw/)')
        self.fw_label = QLabel(f'{sum(len(d) for _, d in recs)} bytes · {where}' if recs else tr('No hay firmware'))
        self.fw_label.setWordWrap(True)
        f.addRow(tr('Firmware original'), self.fw_label)
        again = QPushButton(tr('Extraer de otro ZIP o ezwinit.sys…'), clicked=self._reload_firmware)
        f.addRow('', _left(again))
        f.addRow('', _hint(tr('El original no viene con la app: se saca de tu copia del paquete de EZClient '
                              'y se carga en el grabador cada vez que se enchufa.')))
        return w

    # --- actions ---------------------------------------------------------------------------------
    def _preview_theme(self, *_):
        theme.apply(QApplication.instance(), self.theme.currentData(), self.accent.currentData())
        self._repaint_parent()

    def _repaint_parent(self):
        parent = self.parent()
        if parent is not None and hasattr(parent, 'fill_table'):
            parent.fill_table()
            parent.usage.update()

    def reject(self):
        theme.apply(QApplication.instance(), get(self.settings, 'theme'), get(self.settings, 'accent'))
        self._repaint_parent()
        super().reject()

    def _pick_snap_dir(self):
        d = QFileDialog.getExistingDirectory(self, tr('Carpeta de instantáneas'), self.snap_dir.text())
        if d:
            self.snap_dir.setText(d)

    def _reload_firmware(self):
        path, _ = QFileDialog.getOpenFileName(self, tr('ZIP de EZClient o ezwinit.sys'),
                                              str(downloads_dir()),
                                              'EZClient (*.zip ezwinit.sys);;' + tr('Todos los archivos') + ' (*)')
        if not path:
            return
        try:
            recs = firmware.extract(path)
        except Exception as e:  # noqa: BLE001
            self.fw_label.setText(tr('No se pudo extraer: {e}', e=e))
            return
        firmware.save(recs)
        self.fw_label.setText(f'{sum(len(d) for _, d in recs)} bytes · {firmware.stored_path()}')

    def save(self):
        self.language_changed = self.lang.currentData() != get(self.settings, 'language')
        self.settings.setValue('language', self.lang.currentData())
        self.settings.setValue('auto_read', self.auto_read.isChecked())
        self.settings.setValue('online_info', self.online_info.isChecked())
        self.settings.setValue('theme', self.theme.currentData())
        self.settings.setValue('accent', self.accent.currentData())
        self.settings.setValue('snap_dir', self.snap_dir.text().strip() or default_snap_dir())
        self.settings.setValue('snap_keep', self.snap_keep.value())
        self.settings.setValue('full_backup_before_edit', self.full_backup.isChecked())
        self.settings.setValue('firmware', self.fw_kind.currentData())
        self.settings.setValue('own_loader', self.own_loader.isChecked())
        self.settings.setValue('check_updates', self.check_updates.isChecked())
        self.settings.setValue('betas', self.betas.isChecked())
        self.accept()
