# -*- mode: python ; coding: utf-8 -*-
# PyInstaller spec: Madden NFL 27 한글패치 설치 프로그램 (폴더형, 관리자 권한 요청, 콘솔 창 없음)
# 직접 실행하지 말고 build_release.py 를 쓰세요(.krp·설명서 복사, 압축, 해시까지 한 번에).
#   .venv_build\Scripts\python.exe -m PyInstaller MaddenKR_Setup.spec --distpath release --workpath build_pyi --noconfirm
import os
from PyInstaller.utils.hooks import collect_submodules

DIST = os.path.abspath(SPECPATH)
VERSION = '0.1.0'
FOLDER = 'MaddenKR_%s' % VERSION      # -> release\MaddenKR_0.1.0\MaddenKR_Setup.exe

# fontTools loads table modules by name at run time (ttFont.getTableModule) -> ship them all
hidden = (collect_submodules('fontTools.ttLib.tables') + collect_submodules('fontTools.varLib')
          + collect_submodules('fontTools.pens') + collect_submodules('krpatch') + ['zopfli', 'zopfli.zlib'])

a = Analysis(
    [os.path.join(DIST, 'gui.py')],
    pathex=[DIST],
    binaries=[],
    datas=[],
    hiddenimports=hidden,
    hookspath=[],
    runtime_hooks=[],
    excludes=['numpy', 'scipy', 'matplotlib', 'PIL', 'pandas', 'lxml', 'brotli', 'unicodedata2', 'sympy', 'IPython',
              'pytest', 'pydoc_data'],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='MaddenKR_Setup',
    console=False,            # GUI only, no console window (also for multiprocessing workers)
    uac_admin=True,           # UAC: requireAdministrator (game is under Program Files)
    upx=False,                # UPX-packed exes are flagged by antivirus more often
    debug=False,
    strip=False,
    version=os.path.join(DIST, 'release_files', 'version_info.txt'),
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name=FOLDER,
)
