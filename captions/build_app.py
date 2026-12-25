"""Build the caption program + helper (PyInstaller, one-folder) and pack them as captions\\dist\\captions_app.zip.

    python build_app.py --data DIR                 (DIR = the caption tables: ko\\*.tsv, wm_ids.tsv, speaker.tsv, pauses.tsv,
                                                    clip_durations.tsv, caption_display.default.json)
Needs Python 3.12 + PyInstaller + PySide6 + numpy + PyAudioWPatch (this Python is used as is).

The caption tables are made from EA's game audio/transcripts and are NOT part of this repository, so --data is required.
(caption_display.default.json, the first-run display settings, is in data\\ here; it is copied if DIR lacks one.)

Output tree (what the installer copies to <install>\\), inside the zip under "MaddenKR\\":
    captions\\MaddenKR_Captions.exe  _internal\\  data\\ (tables)   NOTICE_captions.txt  licenses\\
    helper\\MaddenKR_Helper.exe      _internal\\
The version number comes from app_version.py.  Work files go to build_work\\ and dist\\ (deletable).
"""
import argparse
import os
import shutil
import subprocess
import sys
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import app_version  # noqa: E402

WORK = os.path.join(HERE, 'build_work')
OUT = os.path.join(HERE, 'dist', 'MaddenKR')
ZIP = os.path.join(HERE, 'dist', 'captions_app.zip')
NOTICE = os.path.join(HERE, '..', 'installer', 'release_files', 'NOTICE_captions.txt')
LICENSES = os.path.join(HERE, '..', 'installer', 'release_files', 'licenses')
LICENSE_FILES = ('GPL-3.0.txt', 'LGPL-3.0.txt', 'Apache-2.0.txt', 'PortAudio.txt', 'PyInstaller.txt', 'Expat.txt')     # full texts


def pyi(spec):
    subprocess.check_call([sys.executable, '-m', 'PyInstaller', '--noconfirm', '--clean', '--distpath', os.path.join(WORK, 'out'),
                           '--workpath', os.path.join(WORK, 'tmp'), os.path.join(HERE, spec)], cwd=HERE)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--data', required=True, help='caption tables folder (not in this repository)')
    a = ap.parse_args()
    data = os.path.abspath(a.data)
    if not os.path.isdir(os.path.join(data, 'ko')):
        raise SystemExit('%s\\ko 폴더(한글 자막 표)가 없습니다' % data)
    app_version.write_version_files(HERE, WORK)
    shutil.rmtree(OUT, ignore_errors=True)
    os.makedirs(OUT)
    pyi('captions.spec')
    pyi('helper.spec')
    shutil.copytree(os.path.join(WORK, 'out', 'captions'), os.path.join(OUT, 'captions'))
    shutil.copytree(os.path.join(WORK, 'out', 'helper'), os.path.join(OUT, 'helper'))
    shutil.copytree(data, os.path.join(OUT, 'captions', 'data'))
    png = os.path.join(OUT, 'captions', 'data', 'MaddenKR_128.png')               # tray / window icon (the program reads it from data\\)
    if not os.path.exists(png):
        shutil.copyfile(os.path.join(HERE, '..', 'assets', 'MaddenKR_128.png'), png)
    dflt = os.path.join(OUT, 'captions', 'data', 'caption_display.default.json')
    if not os.path.exists(dflt):
        shutil.copyfile(os.path.join(HERE, 'data', 'caption_display.default.json'), dflt)
    shutil.copyfile(NOTICE, os.path.join(OUT, 'captions', 'NOTICE_captions.txt'))
    shutil.copytree(os.path.join(HERE, 'licenses'), os.path.join(OUT, 'captions', 'licenses'))
    for fn in LICENSE_FILES:
        shutil.copyfile(os.path.join(LICENSES, fn), os.path.join(OUT, 'captions', 'licenses', fn))
    with zipfile.ZipFile(ZIP, 'w', zipfile.ZIP_DEFLATED, compresslevel=6, allowZip64=True) as z:
        for root, dirs, files in os.walk(OUT):
            dirs.sort()
            for fn in sorted(files):
                p = os.path.join(root, fn)
                z.write(p, 'MaddenKR/' + os.path.relpath(p, OUT).replace(os.sep, '/'))
    tot = sum(os.path.getsize(os.path.join(d, f)) for d, _, fs in os.walk(OUT) for f in fs)
    print('built', OUT, '%.1f MB' % (tot / 1e6), '->', ZIP, 'version', app_version.VERSION)


if __name__ == '__main__':
    sys.exit(main())
