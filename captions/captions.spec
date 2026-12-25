# -*- mode: python ; coding: utf-8 -*-
# PyInstaller spec: MaddenKR_Captions (one-folder).  Build with build_app.py (it runs this and assembles the tree).
import os
HERE = os.path.dirname(os.path.abspath(SPEC))
SRC = os.path.join(HERE, 'src')

EXCLUDES = [
    'av', 'sherpa_onnx', 'sherpa_onnx_core', 'tkinter', 'ssl', '_ssl', '_hashlib', 'unittest', 'pydoc', 'doctest', 'test', 'tests', 'distutils',
    'setuptools', 'pkg_resources', 'pip', 'IPython', 'matplotlib', 'scipy', 'pandas', 'PIL',
    # development-only / removed paths (acoustic matcher helpers, speech recognition)
    'kocap.asr', 'kocap.asr_server', 'kocap.asrmatch', 'kocap.stream_asr', 'kocap.textmatch', 'kocap.relations',
    # Qt modules this program never uses
    'PySide6.QtNetwork', 'PySide6.QtQml', 'PySide6.QtQuick', 'PySide6.QtQuickWidgets', 'PySide6.QtQuickControls2',
    'PySide6.QtSvg', 'PySide6.QtSvgWidgets', 'PySide6.QtPdf', 'PySide6.QtPdfWidgets', 'PySide6.QtOpenGL',
    'PySide6.QtOpenGLWidgets', 'PySide6.QtSql', 'PySide6.QtTest', 'PySide6.QtXml', 'PySide6.QtDBus',
    'PySide6.QtConcurrent', 'PySide6.QtPrintSupport', 'PySide6.QtDesigner', 'PySide6.QtHelp', 'PySide6.QtUiTools',
    'PySide6.QtWebChannel', 'PySide6.QtWebEngineCore', 'PySide6.QtWebEngineWidgets', 'PySide6.QtMultimedia',
    'PySide6.QtMultimediaWidgets', 'PySide6.Qt3DCore', 'PySide6.QtCharts', 'PySide6.QtBluetooth', 'PySide6.QtNfc',
    'PySide6.QtPositioning', 'PySide6.QtSensors', 'PySide6.QtSerialPort', 'PySide6.QtStateMachine',
    'PySide6.QtRemoteObjects', 'PySide6.QtScxml', 'PySide6.QtTextToSpeech', 'PySide6.QtHttpServer', 'PySide6.QtWebSockets',
]

# files (by lower-case path fragment) that are dropped from the collected Qt tree
DROP = (
    'translations', 'opengl32sw', 'd3dcompiler', 'qt6network', 'qt6qml', 'qt6quick', 'qt6pdf', 'qt6svg', 'qt6opengl',
    'qt6virtualkeyboard', 'qt6designer', 'qtlabs', 'qmltooling',
    'plugins\\imageformats', 'plugins/imageformats', 'plugins\\iconengines', 'plugins/iconengines',
    'plugins\\generic', 'plugins/generic', 'plugins\\networkinformation', 'plugins/networkinformation',
    'plugins\\tls', 'plugins/tls', 'plugins\\platforminputcontexts', 'plugins/platforminputcontexts',
    'plugins\\platformthemes', 'plugins/platformthemes', 'plugins\\egldeviceintegrations', 'plugins/egldeviceintegrations',
    'plugins\\position', 'plugins/position', 'plugins\\sensors', 'plugins/sensors', 'plugins\\multimedia',
    'plugins/multimedia', 'plugins\\sqldrivers', 'plugins/sqldrivers', 'plugins\\printsupport', 'plugins/printsupport',
    'qminimal', 'qdirect2d', 'qwebgl', 'qvnc', 'qlinuxfb', 'qeglfs',
)
KEEP_ALWAYS = ('qwindows',)


def _drop(name):
    n = name.replace('/', '\\').lower()
    if any(k in n for k in KEEP_ALWAYS):
        return False
    return any(k.replace('/', '\\') in n for k in DROP)


a = Analysis([os.path.join(SRC, 'run_captions.py')], pathex=[SRC, HERE], binaries=[], datas=[], hiddenimports=[],
             hookspath=[], runtime_hooks=[], excludes=EXCLUDES, noarchive=False)
a.binaries = [b for b in a.binaries if not _drop(b[0])]
a.datas = [d for d in a.datas if not _drop(d[0])]
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name='MaddenKR_Captions', debug=False, bootloader_ignore_signals=False,
          strip=False, upx=False, console=False, icon=os.path.join(HERE, '..', 'assets', 'MaddenKR.ico'), version=os.path.join(HERE, 'build_work', 'version_captions.txt'))
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name='captions')
