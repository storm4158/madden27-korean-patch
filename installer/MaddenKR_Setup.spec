# -*- mode: python ; coding: utf-8 -*-
# PyInstaller spec: Madden NFL 27 한글 패치 v0.2 설치 프로그램 (폴더형, 관리자 권한 요청, 콘솔 창 없음)
# 직접 실행하지 말고 build_release.py 를 쓰세요(데이터·설명서 넣기, 압축, 해시까지 한 번에).
# 버전은 gui.py 의 APP_VERSION 한 줄에서 읽는다.
import os
import re
from PyInstaller.utils.hooks import collect_submodules

DIST = os.path.abspath(SPECPATH)
with open(os.path.join(DIST, 'gui.py'), encoding='utf-8') as _f:
    VERSION = re.search(r"^APP_VERSION = '([0-9.]+)'", _f.read(), re.M).group(1)
WORK = os.path.abspath(os.environ.get('MADDENKR_PYI_WORK') or os.path.join(DIST, 'build_pyi'))
os.makedirs(WORK, exist_ok=True)

# version resource (file properties > details), generated from VERSION
_v = tuple(int(x) for x in (VERSION.split('.') + ['0', '0', '0'])[:4])
VERSION_FILE = os.path.join(WORK, 'version_info.txt')
with open(VERSION_FILE, 'w', encoding='utf-8') as _f:
    _f.write('''# UTF-8
VSVersionInfo(
  ffi=FixedFileInfo(filevers=%(v)r, prodvers=%(v)r, mask=0x3f, flags=0x0, OS=0x40004, fileType=0x1, subtype=0x0, date=(0, 0)),
  kids=[
    StringFileInfo([
      StringTable(
        u'041204B0',
        [StringStruct(u'CompanyName', u'MaddenKR (unofficial fan project)'),
         StringStruct(u'FileDescription', u'Madden NFL 27 한글 패치 설치 프로그램 (비공식)'),
         StringStruct(u'FileVersion', u'%(s)s'),
         StringStruct(u'InternalName', u'MaddenKR_Setup'),
         StringStruct(u'LegalCopyright', u'Unofficial fan translation. Not affiliated with EA or the NFL.'),
         StringStruct(u'OriginalFilename', u'MaddenKR_Setup.exe'),
         StringStruct(u'ProductName', u'Madden NFL 27 Korean Patch (unofficial)'),
         StringStruct(u'ProductVersion', u'%(s)s')])
    ]),
    VarFileInfo([VarStruct(u'Translation', [0x0412, 1200])])
  ]
)
''' % dict(v=_v, s=VERSION))

# krpatch (W1/W3) without its tests; wmx engine (W2) as top-level modules; W4 start-up registration module
krpatch_mods = [m for m in collect_submodules('krpatch') if not m.startswith('krpatch.tests')]
hidden = (krpatch_mods + ['wmxengine', 'wmxformat', 'startup', 'compression', 'compression.zstd', '_zstd']
          # fontTools loads table modules by name at run time (ttFont.getTableModule) -> ship them all
          + collect_submodules('fontTools.ttLib.tables') + collect_submodules('fontTools.varLib')
          + collect_submodules('fontTools.pens') + ['zopfli', 'zopfli.zlib'])

ICON = os.path.join(DIST, '..', 'assets', 'MaddenKR.ico')    # 설치기 exe 아이콘 + 창 아이콘(datas)

a = Analysis(
    [os.path.join(DIST, 'gui.py')],
    pathex=[DIST, os.path.join(DIST, 'wmx'), os.path.join(DIST, '..', 'captions', 'helper')],
    binaries=[],
    datas=[(ICON, '.')],
    hiddenimports=hidden,
    hookspath=[],
    runtime_hooks=[],
    excludes=['krpatch.tests', 'numpy', 'scipy', 'matplotlib', 'PIL', 'pandas', 'lxml', 'brotli', 'unicodedata2',
              'sympy', 'IPython', 'pytest', 'pydoc_data', 'test', 'unittest'],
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
    uac_admin=True,           # UAC: requireAdministrator (game is usually under Program Files)
    upx=False,                # UPX-packed exes are flagged by antivirus more often
    debug=False,
    strip=False,
    version=VERSION_FILE,
    icon=ICON,
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name='MaddenKR_Setup',
)
