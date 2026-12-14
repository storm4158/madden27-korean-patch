"""배포 폴더 만들기: PyInstaller 빌드 + .krp 넣기 + 설명서 + 압축(zip) + 해시.

  build_release.bat                       전체 빌드 (exe 다시 만들기 + out\\MaddenKR_0.1.0_26919752.krp 넣기 + zip)
  build_release.bat --krp-only            exe는 그대로 두고 .krp만 새로 넣고 zip 다시 만들기 (새 .krp가 나왔을 때)
  build_release.bat --krp 다른.krp        다른 위치의 .krp 사용
  build_release.bat --no-zip              zip 만들지 않음
  build_release.bat --sha <sha256>        넣을 .krp의 sha256이 이 값이 아니면 중단 (제작 담당이 알려 준 값과 대조)

결과: tools\\dist\\release\\MaddenKR_0.1.0\\ (MaddenKR_Setup.exe, MaddenKR_0.1.0_26919752.krp, 설명서.txt, _internal\\)
      tools\\dist\\release\\MaddenKR_0.1.0.zip, tools\\dist\\release\\release_info.json
반드시 tools\\dist\\.venv_build 의 Python으로 실행한다(다른 Python이면 그 Python으로 다시 실행)."""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
import zipfile

DIST = os.path.dirname(os.path.abspath(__file__))
VENV_PY = os.path.join(DIST, '.venv_build', 'Scripts', 'python.exe')
VERSION = '0.1.0'
BUILD = '26919752'
FOLDER = 'MaddenKR_%s' % VERSION
KRP_NAME = 'MaddenKR_%s_%s.krp' % (VERSION, BUILD)
REL = os.path.join(DIST, 'release')
OUTDIR = os.path.join(REL, FOLDER)
EXE = os.path.join(OUTDIR, 'MaddenKR_Setup.exe')


def sha_file(p):
    h = hashlib.sha256()
    with open(p, 'rb') as f:
        for c in iter(lambda: f.read(1 << 20), b''):
            h.update(c)
    return h.hexdigest()


def dir_size(d):
    n = c = 0
    for root, _, files in os.walk(d):
        for f in files:
            n += os.path.getsize(os.path.join(root, f))
            c += 1
    return n, c


def check_krp(path):
    sys.path.insert(0, DIST)
    from krpatch.krpfile import Krp
    k = Krp(path)
    m = k.manifest
    for i in range(len(k.segments)):           # full integrity check of every xz segment (sha256)
        k.segment_bytes(i)
    if str(m['buildid']) != BUILD or m['patch_version'] != VERSION:
        raise SystemExit('패치 파일 판이 다릅니다: patch %s build %s (기대 %s / %s)' % (m['patch_version'], m['buildid'], VERSION, BUILD))
    return dict(file=KRP_NAME, size=os.path.getsize(path), sha256=sha_file(path), created=m.get('created'),
                writes=len(m['writes']), cas=len(m['cas']), plans=[p['name'] for p in m['plans']])


def main(argv):
    if os.path.normcase(os.path.abspath(sys.executable)) != os.path.normcase(VENV_PY):
        return subprocess.call([VENV_PY, os.path.abspath(__file__)] + argv)
    krp = os.path.join(DIST, 'out', KRP_NAME)
    if '--krp' in argv:
        krp = os.path.abspath(argv[argv.index('--krp') + 1])
    krp_only = '--krp-only' in argv
    if not os.path.isfile(krp):
        raise SystemExit('패치 파일이 없습니다: %s' % krp)
    t0 = time.time()
    print('패치 파일 확인:', krp, flush=True)
    kinfo = check_krp(krp)
    if '--sha' in argv and kinfo['sha256'].lower() != argv[argv.index('--sha') + 1].lower():
        raise SystemExit('패치 파일 sha256이 다릅니다: %s (기대 %s)' % (kinfo['sha256'], argv[argv.index('--sha') + 1]))
    print('  %s writes, plans: %s' % (kinfo['writes'], ', '.join(kinfo['plans'])), flush=True)
    if krp_only:
        if not os.path.isfile(EXE):
            raise SystemExit('exe가 아직 없습니다. 먼저 전체 빌드(build_release.bat)를 하세요.')
    else:
        print('PyInstaller 빌드…', flush=True)
        r = subprocess.call([sys.executable, '-m', 'PyInstaller', os.path.join(DIST, 'MaddenKR_Setup.spec'), '--noconfirm',
                             '--clean', '--distpath', REL, '--workpath', os.path.join(DIST, 'build_pyi'), '--log-level', 'WARN'],
                            cwd=DIST)
        if r:
            raise SystemExit('PyInstaller 실패 (%d)' % r)
    for f in os.listdir(OUTDIR):                       # only one .krp next to the exe
        if f.lower().endswith('.krp'):
            os.remove(os.path.join(OUTDIR, f))
    shutil.copyfile(krp, os.path.join(OUTDIR, KRP_NAME))
    if sha_file(os.path.join(OUTDIR, KRP_NAME)) != kinfo['sha256']:          # bundled copy == source
        raise SystemExit('복사한 패치 파일의 sha256이 원본과 다릅니다')
    with open(os.path.join(DIST, 'release_files', '설명서.txt'), encoding='utf-8-sig') as f:
        txt = f.read()
    with open(os.path.join(OUTDIR, '설명서.txt'), 'w', encoding='utf-8-sig', newline='\r\n') as f:
        f.write(txt)
    with open(os.path.join(DIST, 'release_files', 'THIRD_PARTY_LICENSES.txt'), encoding='utf-8-sig') as f:
        txt = f.read()
    with open(os.path.join(OUTDIR, 'THIRD_PARTY_LICENSES.txt'), 'w', encoding='utf-8-sig', newline='\r\n') as f:
        f.write(txt)
    size, count = dir_size(OUTDIR)
    info = dict(version=VERSION, game_build=BUILD, built=time.strftime('%Y-%m-%d %H:%M:%S'), folder=OUTDIR,
                folder_bytes=size, folder_files=count, exe_sha256=sha_file(EXE), exe_bytes=os.path.getsize(EXE), krp=kinfo)
    if '--no-zip' not in argv:
        zp = os.path.join(REL, FOLDER + '.zip')
        with zipfile.ZipFile(zp + '.part', 'w', zipfile.ZIP_DEFLATED, compresslevel=9) as z:
            for root, _, files in os.walk(OUTDIR):
                for fn in sorted(files):
                    p = os.path.join(root, fn)
                    z.write(p, os.path.relpath(p, REL))
        os.replace(zp + '.part', zp)
        info.update(zip=zp, zip_bytes=os.path.getsize(zp), zip_sha256=sha_file(zp))
    with open(os.path.join(REL, 'release_info.json'), 'w', encoding='utf-8') as f:
        json.dump(info, f, ensure_ascii=False, indent=1)
    print('완료 (%.0f초)' % (time.time() - t0))
    print('  폴더: %s (%.1f MB, 파일 %d개)' % (OUTDIR, size / 1e6, count))
    print('  exe sha256: %s' % info['exe_sha256'])
    print('  krp sha256: %s' % kinfo['sha256'])
    if 'zip' in info:
        print('  zip: %s (%.1f MB)' % (info['zip'], info['zip_bytes'] / 1e6))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
