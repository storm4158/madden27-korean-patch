# -*- mode: python ; coding: utf-8 -*-
# PyInstaller spec: MaddenKR_Helper (one-folder, standard library only, no Qt / numpy).
import os
HERE = os.path.dirname(os.path.abspath(SPEC))
H = os.path.join(HERE, 'helper')
EXCLUDES = ['numpy', 'PySide6', 'shiboken6', 'av', 'tkinter', 'unittest', 'pydoc', 'doctest', 'test', 'distutils',
            'setuptools', 'pkg_resources', 'xml', 'html', 'asyncio', 'sqlite3', 'ssl',
            'multiprocessing', 'concurrent', 'curses', 'lib2to3', '_hashlib', 'decimal', '_decimal', 'lzma', 'bz2']
a = Analysis([os.path.join(H, 'helper_main.py')], pathex=[H, HERE], binaries=[], datas=[], hiddenimports=['startup', 'winreg', 'app_version'],
             hookspath=[], runtime_hooks=[], excludes=EXCLUDES, noarchive=False)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name='MaddenKR_Helper', debug=False, bootloader_ignore_signals=False,
          strip=False, upx=False, console=False, icon=os.path.join(HERE, '..', 'assets', 'MaddenKR.ico'), version=os.path.join(HERE, 'build_work', 'version_helper.txt'))
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name='helper')
