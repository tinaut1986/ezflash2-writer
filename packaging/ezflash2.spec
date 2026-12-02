# PyInstaller spec for the app (one folder; on macOS also the .app bundle).
#   python -m PyInstaller --noconfirm packaging/ezflash2.spec
# Output: dist/EZFlash2Writer/ (Windows, Linux) or dist/EZ-Flash II Writer.app (macOS).
import pathlib
import sys

ROOT = pathlib.Path(SPECPATH).parent
PKG = ROOT / 'ezflash2'
sys.path.insert(0, str(ROOT))
from ezflash2 import __version__  # noqa: E402

datas = [(str(PKG / name), 'ezflash2') for name in (
    'ezwriter_open.hex', 'gap_stub.bin', 'icon.png', 'own_loader.gba', 'save_patch.bin')]
datas.append((str(PKG / 'locale'), 'ezflash2/locale'))
datas += [(str(ROOT / 'LICENSE'), '.'), (str(ROOT / 'THIRD-PARTY-NOTICES.md'), '.')]

# Qt modules the app does not use (it needs QtCore, QtGui, QtWidgets)
unused_qt = ['Qt3DAnimation', 'Qt3DCore', 'Qt3DExtras', 'Qt3DInput', 'Qt3DLogic', 'Qt3DRender', 'QtBluetooth',
             'QtCharts', 'QtConcurrent', 'QtDataVisualization', 'QtDesigner', 'QtGraphs', 'QtHelp', 'QtHttpServer',
             'QtLocation', 'QtMultimedia', 'QtMultimediaWidgets', 'QtNetwork', 'QtNetworkAuth', 'QtNfc',
             'QtOpenGL', 'QtOpenGLWidgets', 'QtPdf', 'QtPdfWidgets', 'QtPositioning', 'QtQml', 'QtQuick',
             'QtQuick3D', 'QtQuickControls2', 'QtQuickWidgets', 'QtRemoteObjects', 'QtScxml', 'QtSensors',
             'QtSerialBus', 'QtSerialPort', 'QtSpatialAudio', 'QtSql', 'QtStateMachine', 'QtSvg', 'QtSvgWidgets',
             'QtTest', 'QtTextToSpeech', 'QtUiTools', 'QtWebChannel', 'QtWebEngineCore', 'QtWebEngineQuick',
             'QtWebEngineWidgets', 'QtWebSockets', 'QtWebView', 'QtXml']

a = Analysis(
    [str(ROOT / 'ezflash2_writer.pyw')],
    pathex=[str(ROOT)],
    datas=datas,
    hiddenimports=['ezflash2._build'] if (PKG / '_build.py').is_file() else [],
    excludes=['tkinter', 'unittest', 'pydoc'] + ['PySide6.' + m for m in unused_qt],
    noarchive=False,
)
# Qt libraries and plugins dragged in by plugins the app does not need (software OpenGL, Quick/QML, PDF,
# network, virtual keyboard) and Qt's own translations (the app has its own texts)
DROP = ('opengl32sw', 'Qt6Quick', 'Qt6Qml', 'Qt6Pdf', 'Qt6Network', 'Qt6OpenGL', 'Qt6VirtualKeyboard', 'Qt6Svg',
        'libQt6Quick', 'libQt6Qml', 'libQt6Pdf', 'libQt6Network', 'libQt6OpenGL', 'libQt6VirtualKeyboard',
        'QtQuick', 'QtQml', 'QtPdf', 'QtNetwork', 'QtOpenGL', 'QtVirtualKeyboard', 'QtSvg',
        'qtvirtualkeyboardplugin', 'qpdf', 'qsvg', 'qdirect2d', 'qoffscreen', 'qminimal')


def keep(entry):
    dest = entry[0].replace(chr(92), "/")
    name = dest.rsplit('/', 1)[-1]
    if '/translations/' in dest and name.endswith('.qm'):
        return False
    return not any(name.startswith(d) for d in DROP)


a.binaries = [e for e in a.binaries if keep(e)]
a.datas = [e for e in a.datas if keep(e)]
pyz = PYZ(a.pure)
icon = str(ROOT / 'packaging' / ('icon.icns' if sys.platform == 'darwin' else 'icon.ico'))
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name='EZFlash2Writer', console=False, icon=icon,
          upx=False)
coll = COLLECT(exe, a.binaries, a.datas, name='EZFlash2Writer', upx=False)
if sys.platform == 'darwin':
    app = BUNDLE(coll, name='EZ-Flash II Writer.app', icon=icon, bundle_identifier='com.tinaut1986.ezflash2writer',
                 info_plist={'CFBundleShortVersionString': __version__, 'CFBundleVersion': __version__,
                             'NSHighResolutionCapable': True})
