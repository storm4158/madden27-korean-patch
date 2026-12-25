"""자막 프로그램·도우미의 버전 번호는 여기 한 곳에만 적는다.

helper_main.py(--version, 기록)와 run_captions.py(기록)가 이 값을 읽고, 빌드가 exe 속성(version_*.txt)의 번호를 이 값으로
채운다(write_version_files).
"""
VERSION = '0.2.2'


def write_version_files(src_dir, out_dir):
    """version_*.txt 틀의 번호 자리(@VER4@, @VER_TUPLE@, @VER@)를 채워 out_dir에 쓴다."""
    import os
    nums = ([int(x) for x in VERSION.split('.')] + [0, 0, 0, 0])[:4]
    os.makedirs(out_dir, exist_ok=True)
    for n in ('version_captions.txt', 'version_helper.txt'):
        with open(os.path.join(src_dir, n), encoding='utf-8') as f:
            s = f.read()
        s = s.replace('@VER_TUPLE@', ', '.join(map(str, nums))).replace('@VER4@', '.'.join(map(str, nums)))
        s = s.replace('@VER@', VERSION)
        if '@' in s:
            raise SystemExit(f'{n}: 채우지 못한 번호 자리')
        with open(os.path.join(out_dir, n), 'w', encoding='utf-8') as f:
            f.write(s)
