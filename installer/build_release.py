"""v0.2 출시 묶음 만들기: PyInstaller(설치기) + data(text.krp, captions.wmx, captions_app.zip, overlay_app.zip)
+ README·NOTICE·라이선스 전문 + zip + 해시.

  python build_release.py --krp F --wmx F                 전체 (exe 다시 빌드 + 묶기 + zip)
  python build_release.py --krp F --wmx F --no-exe        exe는 그대로 두고 data·문서만 다시 넣고 zip (새 데이터가 나왔을 때)
  python build_release.py --krp F --wmx F --no-zip        zip 만들지 않음
  python build_release.py ... --stage NAME                <out>\\NAME\\ 아래에 따로 만듦(검수 중인 출시 폴더를 덮지 않음)
  python build_release.py ... --out DIR                   결과 위치 (기본 installer\\release_out)
  python build_release.py ... --captions-zip F --overlay-zip F     다른 위치의 자막·오버레이 zip
  captions_app.zip은 captions\\NOTICE_captions.txt를 release_files 정리본으로 바꾸고 라이선스 전문을 더해 다시 묶어 넣는다.

결과: <out>\\MaddenKR_<버전>\\  (MaddenKR_Setup.exe, _internal\\, data\\, README.txt, NOTICE.txt, licenses\\)
      <out>\\MaddenKR_<버전>.zip, <out>\\release_info.json
버전은 gui.py 의 APP_VERSION 한 줄에서 읽는다(spec도 같음).
빌드 Python: 3.14 + pyinstaller + fonttools + zopflipy (이 스크립트를 실행한 Python을 그대로 쓴다).
text.krp·captions.wmx 는 저장소에 없다(게임 원본에서 만드는 개발용 도구의 결과물): --krp, --wmx 로 반드시 지정한다.
자막 프로그램 zip(captions_app.zip)은 captions\\build_app.py, 오버레이 zip은 overlay\\build.py 가 만든다."""
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
import zipfile

DIST = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(DIST)
REL = os.path.join(DIST, 'release_out')
FILES = os.path.join(DIST, 'release_files')   # README.txt, NOTICE.txt, NOTICE_captions.txt, licenses\ (손으로 고친 원본)
DEFAULT_CAP = os.path.join(REPO, 'captions', 'dist', 'captions_app.zip')
DEFAULT_OV_GLOB = os.path.join(REPO, 'overlay', 'dist', 'MaddenKR_Overlay_{v}.zip')
STORE_EXT = ('.krp', '.wmx', '.zip', '.exe', '.dll', '.pyd')     # already compressed / binary: zip stored
DOC_FORBIDDEN = ['[초안]', '받을 예정', 'third_party', 'ko_captions_ui03', '시작 메뉴', '여기에 적을 것', '[릴리스 묶음']
CAP_NOTICE = 'captions/NOTICE_captions.txt'         # 설치되는 자막 프로그램 폴더의 고지 → release_files 정리본으로 바꿈
# 개발 PC 경로·사용자 이름이 문서·exe에 박히지 않았는지 검사할 문자열. 환경 변수 MADDENKR_FORBIDDEN(쉼표로 구분)에
# 자기 PC의 사용자 이름·작업 폴더 이름을 적어 두면 함께 검사한다.
FORBIDDEN = [b'.venv'] + [s.strip().encode() for s in os.environ.get('MADDENKR_FORBIDDEN', '').split(',') if s.strip()]
NOTE_PATHS = re.compile(rb'(?i)(?<![a-z0-9])(?:qa|tools)[\\/][a-z0-9_]+')      # 작업 폴더 이름: 함께 넣는 글자 파일(사전·문서) 안
CAP_LICENSES = ('GPL-3.0.txt', 'LGPL-3.0.txt', 'Apache-2.0.txt', 'PortAudio.txt', 'PyInstaller.txt', 'Expat.txt')   # 자막 프로그램 폴더에도 넣는 전문


def version():
    with open(os.path.join(DIST, 'gui.py'), encoding='utf-8') as f:
        return re.search(r"^APP_VERSION = '([0-9.]+)'", f.read(), re.M).group(1)


def sha_file(p):
    h = hashlib.sha256()
    with open(p, 'rb') as f:
        for c in iter(lambda: f.read(8 << 20), b''):
            h.update(c)
    return h.hexdigest()


def dir_size(d):
    n = c = 0
    for root, _, files in os.walk(d):
        for f in files:
            n += os.path.getsize(os.path.join(root, f))
            c += 1
    return n, c


def arg(argv, name, default=None):
    return argv[argv.index(name) + 1] if name in argv else default


def check_inputs(V, krp, wmx, cap, ov):
    sys.path.insert(0, DIST)
    out = {}
    from krpatch.krpfile import Krp
    import krpatch
    if krpatch.__version__ != V:
        print('  주의: krpatch.__version__ %s != %s' % (krpatch.__version__, V))
    k = Krp(krp)
    m = k.manifest
    if (m.get('format') or k.format) != 'KRP2':
        raise SystemExit('text.krp 형식이 KRP2가 아닙니다: %s' % krp)
    if m.get('patch_version') != V:
        print('  주의: text.krp patch_version %s != %s' % (m.get('patch_version'), V))
    for i in range(len(k.segments)):           # full integrity check of every xz segment (sha256)
        k.segment_bytes(i)
    out['text.krp'] = dict(src=krp, size=os.path.getsize(krp), sha256=sha_file(krp), mtime=time.ctime(os.path.getmtime(krp)),
                           writes=len(m['writes']), plans=len(m.get('plans') or []), target_build=m.get('target_build'),
                           game_version=m.get('game_version'), created=m.get('created'))
    with open(wmx, 'rb') as f:
        magic = f.read(4)
        if magic not in (b'WMX1', b'WMX2'):
            raise SystemExit('captions.wmx 머리가 WMX1/WMX2가 아닙니다: %s' % wmx)
    try:
        sys.path.insert(0, os.path.join(DIST, 'wmx'))
        from wmxformat import WmxFile
        w = WmxFile(wmx)
        rows = w.rows
        cas = len(w.cas)
    except Exception as ex:          # noqa: BLE001
        rows, cas = None, None
        print('  주의: captions.wmx 메타를 읽지 못함: %s' % ex)
    out['captions.wmx'] = dict(format=magic.decode(), src=wmx, size=os.path.getsize(wmx), sha256=sha_file(wmx), mtime=time.ctime(os.path.getmtime(wmx)),
                               rows=rows if isinstance(rows, int) else None, cas=cas)
    for name, p, marker in (('captions_app.zip', cap, 'captions/MaddenKR_Captions.exe'),
                            ('overlay_app.zip', ov, 'MaddenKR_Overlay.exe')):
        with zipfile.ZipFile(p) as z:
            bad = z.testzip()
            if bad:
                raise SystemExit('%s 손상: %s' % (p, bad))
            names = z.namelist()
            if not any(n.endswith(marker) for n in names):
                raise SystemExit('%s 안에 %s가 없습니다' % (p, marker))
        out[name] = dict(src=p, size=os.path.getsize(p), sha256=sha_file(p), mtime=time.ctime(os.path.getmtime(p)),
                         files=len(names))
    return out


def audit_exe(folder):
    """forbidden strings in the setup exe folder (plain files + decompressed PYZ entries)."""
    hits = []
    for root, _, files in os.walk(folder):
        for fn in files:
            p = os.path.join(root, fn)
            if os.path.relpath(p, folder).split(os.sep)[0] == 'data':
                continue
            with open(p, 'rb') as f:
                b = f.read()
            for s in FORBIDDEN:
                if s.lower() in b.lower():
                    hits.append('%s: %s' % (os.path.relpath(p, folder), s.decode()))
    try:
        import marshal
        from PyInstaller.archive.readers import CArchiveReader
        car = CArchiveReader(os.path.join(folder, 'MaddenKR_Setup.exe'))
        n = 0
        readers = []
        for name, entry in car.toc.items():
            if entry[-1] == 'z':                              # PKG_ITEM_PYZ
                readers.append(car.open_embedded_archive(name))
            elif entry[-1] in ('s', 'm', 'M'):                # entry scripts / modules
                data = car.extract(name)
                for s in FORBIDDEN:
                    if data and s.lower() in bytes(data).lower():
                        hits.append('exe:%s: %s' % (name, s.decode()))
        for r in readers:
            for name in r.toc:
                try:
                    data = r.extract(name)
                except Exception:          # noqa: BLE001
                    continue
                if not isinstance(data, (bytes, bytearray)):
                    data = marshal.dumps(data)
                n += 1
                for s in FORBIDDEN:
                    if s.lower() in data.lower():
                        hits.append('PYZ:%s: %s' % (name, s.decode()))
        print('  PYZ 모듈 %d개 검사' % n)
    except Exception as ex:          # noqa: BLE001
        print('  주의: PYZ 검사를 못 함: %s' % ex)
    return hits


def audit_zip(path):
    """data 안의 프로그램 zip(자막·오버레이)도 본다: 개발 경로·사용자 이름은 모든 파일, 작업 폴더 이름은 글자 파일."""
    hits = []
    with zipfile.ZipFile(path) as z:
        for n in z.namelist():
            b = z.read(n)
            hits += ['%s!%s: %s' % (os.path.basename(path), n, s.decode()) for s in FORBIDDEN if s.lower() in b.lower()]
            if n.lower().endswith(('.tsv', '.json', '.txt', '.md', '.ini')) and '/_internal/' not in n and '/licenses/' not in n:
                m = NOTE_PATHS.findall(b)
                if m:
                    hits.append('%s!%s: 작업 폴더 이름 %d곳(예 %s)' % (os.path.basename(path), n, len(m), m[0].decode('utf-8', 'replace')))
    return hits


def repack_captions(src, dst):
    r"""captions_app.zip -> 같은 내용 + captions\NOTICE_captions.txt 를 release_files 정리본으로 교체
    + captions\licenses\ 에 CAP_LICENSES 전문 추가 (입력 zip은 고치지 않음)."""
    def doc(path):
        with open(path, encoding='utf-8-sig') as f:
            return ('\ufeff' + f.read().replace('\r\n', '\n').replace('\n', '\r\n')).encode('utf-8')
    with zipfile.ZipFile(src) as zi:
        names = zi.namelist()
        base = next((n[:-len(CAP_NOTICE)] for n in names if n.endswith(CAP_NOTICE)), None)
        if base is None:
            raise SystemExit('captions_app.zip 안에 %s가 없습니다' % CAP_NOTICE)
        add = {base + CAP_NOTICE: doc(os.path.join(FILES, 'NOTICE_captions.txt'))}
        for fn in CAP_LICENSES:
            add[base + 'captions/licenses/' + fn] = doc(os.path.join(FILES, 'licenses', fn))
        with zipfile.ZipFile(dst, 'w', zipfile.ZIP_DEFLATED, compresslevel=6, allowZip64=True) as zo:
            for info in zi.infolist():
                if info.filename in add:
                    continue
                zo.writestr(info, zi.read(info.filename), compress_type=info.compress_type)
            for n, b in add.items():
                zo.writestr(n, b, compress_type=zipfile.ZIP_DEFLATED)
    with zipfile.ZipFile(dst) as z:
        if z.testzip():
            raise SystemExit('다시 묶은 captions_app.zip 확인 실패')
    return sorted(add)


def write_text(src, dst):
    with open(src, encoding='utf-8-sig') as f:
        txt = f.read()
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    with open(dst, 'w', encoding='utf-8-sig', newline='\r\n') as f:
        f.write(txt)


def main(argv):
    V = version()
    FOLDER = 'MaddenKR_%s' % V
    stage = arg(argv, '--stage')                 # 다른 폴더에 만들기(<out>\\<stage>\\): 검수 중인 출시 폴더를 덮지 않음
    ROOT0 = os.path.abspath(arg(argv, '--out', REL))
    ROOT = os.path.join(ROOT0, stage) if stage else ROOT0
    OUT = os.path.join(ROOT, FOLDER)
    PYI_DIST = os.path.join(ROOT, '_pyi')
    PYI_WORK = os.path.join(ROOT, '_build_pyi') if stage else os.path.join(DIST, 'build_pyi')
    if not arg(argv, '--krp') or not arg(argv, '--wmx'):
        raise SystemExit('--krp <text.krp> 와 --wmx <captions.wmx> 를 지정하세요 (저장소에는 들어 있지 않습니다)')
    krp = os.path.abspath(arg(argv, '--krp'))
    wmx = os.path.abspath(arg(argv, '--wmx'))
    cap = os.path.abspath(arg(argv, '--captions-zip', DEFAULT_CAP))
    ov = os.path.abspath(arg(argv, '--overlay-zip', DEFAULT_OV_GLOB.format(v=V)))
    t0 = time.time()
    print('버전 %s' % V, flush=True)
    for p in (krp, wmx, cap, ov):
        if not os.path.isfile(p):
            raise SystemExit('입력 파일이 없습니다: %s' % p)
    print('입력 확인…', flush=True)
    inputs = check_inputs(V, krp, wmx, cap, ov)
    for k, v in inputs.items():
        print('  %-17s %12s B  %s  (%s)' % (k, format(v['size'], ','), v['sha256'][:16], v['mtime']), flush=True)
    if '--no-exe' not in argv:
        print('PyInstaller 빌드…', flush=True)
        env = dict(os.environ, MADDENKR_PYI_WORK=PYI_WORK)
        r = subprocess.call([sys.executable, '-m', 'PyInstaller', os.path.join(DIST, 'MaddenKR_Setup.spec'), '--noconfirm',
                             '--clean', '--distpath', PYI_DIST, '--workpath', PYI_WORK,
                             '--log-level', 'WARN'], cwd=DIST, env=env)
        if r:
            raise SystemExit('PyInstaller 실패 (%d)' % r)
    exe_dir = os.path.join(PYI_DIST, 'MaddenKR_Setup')
    if not os.path.isfile(os.path.join(exe_dir, 'MaddenKR_Setup.exe')):
        raise SystemExit('exe가 없습니다. --no-exe 없이 다시 실행하세요: %s' % exe_dir)
    # ---- assemble
    if os.path.isdir(OUT):
        shutil.rmtree(OUT)
    shutil.copytree(exe_dir, OUT)
    data = os.path.join(OUT, 'data')
    os.makedirs(data)
    for name, src in (('text.krp', krp), ('captions.wmx', wmx), ('overlay_app.zip', ov)):
        shutil.copyfile(src, os.path.join(data, name))
        if sha_file(os.path.join(data, name)) != inputs[name]['sha256']:
            raise SystemExit('복사한 %s의 sha256이 원본과 다릅니다' % name)
    replaced = repack_captions(cap, os.path.join(data, 'captions_app.zip'))
    inputs['captions_app.zip'].update(packed_sha256=sha_file(os.path.join(data, 'captions_app.zip')),
                                      packed_size=os.path.getsize(os.path.join(data, 'captions_app.zip')), replaced=replaced)
    print('  captions_app.zip 다시 묶음: %s' % ', '.join(n.split('/', 1)[-1] for n in replaced), flush=True)
    write_text(os.path.join(FILES, 'README.txt'), os.path.join(OUT, 'README.txt'))
    write_text(os.path.join(FILES, 'NOTICE.txt'), os.path.join(OUT, 'NOTICE.txt'))
    for fn in sorted(os.listdir(os.path.join(FILES, 'licenses'))):
        write_text(os.path.join(FILES, 'licenses', fn), os.path.join(OUT, 'licenses', fn))
    # ---- audit
    print('검사…', flush=True)
    hits = audit_exe(OUT)
    for fn in ('captions_app.zip', 'overlay_app.zip'):
        hits += audit_zip(os.path.join(data, fn))
    docs = {fn: open(os.path.join(OUT, fn), 'rb').read() for fn in ('README.txt', 'NOTICE.txt')}
    with zipfile.ZipFile(os.path.join(data, 'captions_app.zip')) as z:
        docs['captions_app.zip:' + CAP_NOTICE] = z.read(next(n for n in z.namelist() if n.endswith(CAP_NOTICE)))
    for fn, b in docs.items():
        hits += ['%s: %s' % (fn, s.decode()) for s in FORBIDDEN if s.lower() in b.lower()]
        t = b.decode('utf-8-sig', 'replace')
        hits += ['%s: %s' % (fn, s) for s in DOC_FORBIDDEN if s in t]
        if V not in t.split('\n', 1)[0]:
            hits.append('%s: 제목의 판 번호가 %s가 아님' % (fn, V))
        for ref in re.findall(r'licenses[\\/]([\w.-]+\.txt)', t):
            if not fn.startswith('captions') and not os.path.isfile(os.path.join(OUT, 'licenses', ref)) and \
                    ref not in ('Python_LICENSE.txt', 'numpy_LICENSE.txt', 'PyAudioWPatch_LICENSE.txt'):
                hits.append('%s: 없는 라이선스 파일을 가리킴 %s' % (fn, ref))
    if hits:
        print('  금지 문자열 발견:\n    ' + '\n    '.join(hits[:50]))
        if '--allow-audit' not in argv:
            raise SystemExit('검사 실패')
    else:
        print('  금지 문자열 0건 (개발 경로·사용자 이름)')
    size, count = dir_size(OUT)
    exe = os.path.join(OUT, 'MaddenKR_Setup.exe')
    info = dict(version=V, built=time.strftime('%Y-%m-%d %H:%M:%S'), folder=OUT, folder_bytes=size, folder_files=count,
                exe_sha256=sha_file(exe), exe_bytes=os.path.getsize(exe),
                setup_bytes=dir_size(exe_dir)[0], inputs=inputs,
                files={os.path.relpath(os.path.join(r, f), OUT): os.path.getsize(os.path.join(r, f))
                       for r, _, fs in os.walk(OUT) for f in fs
                       if os.path.relpath(r, OUT).split(os.sep)[0] != '_internal'})
    if '--no-zip' not in argv:
        zp = os.path.join(ROOT, FOLDER + '.zip')
        print('zip…', flush=True)
        with zipfile.ZipFile(zp + '.part', 'w', zipfile.ZIP_DEFLATED, compresslevel=6, allowZip64=True) as z:
            for root, dirs, files in os.walk(OUT):
                dirs.sort()
                for fn in sorted(files):
                    p = os.path.join(root, fn)
                    ct = zipfile.ZIP_STORED if fn.lower().endswith(STORE_EXT) and os.path.getsize(p) > (1 << 20) \
                        else zipfile.ZIP_DEFLATED
                    z.write(p, os.path.relpath(p, ROOT), compress_type=ct)
        os.replace(zp + '.part', zp)
        with zipfile.ZipFile(zp) as z:
            if z.testzip():
                raise SystemExit('zip 확인 실패')
        info.update(zip=zp, zip_bytes=os.path.getsize(zp), zip_sha256=sha_file(zp))
    with open(os.path.join(ROOT, 'release_info.json'), 'w', encoding='utf-8') as f:
        json.dump(info, f, ensure_ascii=False, indent=1)
    print('완료 (%.0f초)' % (time.time() - t0))
    print('  폴더: %s (%.1f MB, 파일 %d개)' % (OUT, size / 1e6, count))
    print('  설치기(exe+_internal): %.1f MB' % (info['setup_bytes'] / 1e6))
    if 'zip' in info:
        print('  zip: %s (%.1f MB) sha256 %s' % (info['zip'], info['zip_bytes'] / 1e6, info['zip_sha256']))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
