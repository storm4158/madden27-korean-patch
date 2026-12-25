"""매든 한글 오버레이 배포판 빌드(PyInstaller onedir, 인터넷 사용 없음).

    python build.py            (이 폴더에서. Python 3.14 + requirements.txt + pyinstaller==6.22.3 이 있는 가상환경)
순서: PyInstaller(src\\live.py) → 설정·사전·설명서를 exe 옆에 복사 → 정리(라이선스 전문 포함) → 개인/시험 기록 검사 → zip
    python build.py --repack   exe는 그대로 두고 설정·사전·문서만 정리해 zip을 다시 만듦
결과: dist\\MaddenKR_Overlay\\ , dist\\MaddenKR_Overlay_<버전>.zip   (설치기 build_release.py 의 --overlay-zip 입력)
"""
import json
import os
import re
import shutil
import subprocess
import sys
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
VER = "0.2.2"
OUT = os.path.join(HERE, "dist", "MaddenKR_Overlay")


LICENSES = os.path.join(HERE, "..", "installer", "release_files", "licenses")
LICENSE_FILES = ("Python-3.14.txt", "Pillow.txt", "PyWinRT.txt", "Apache-2.0.txt", "Expat.txt", "PyInstaller.txt")
NOTE_TAGS = ("[대문자]", "[정확]", "[한줄]")          # matcher.py가 읽는 비고 표시. 나머지 비고는 작업 메모라 배포하지 않음


def clean_out():
    """배포 폴더(OUT) 정리: 사전 비고의 작업 메모 지움, 설정 설명의 틀린 위치 고침, 라이선스 전문 넣기."""
    p = os.path.join(OUT, "server_dict.tsv")
    with open(p, encoding="utf-8-sig", newline="") as f:
        lines = f.read().replace("\r\n", "\n").split("\n")
    head = lines[0].split("\t")
    k = head.index("비고")
    out = [lines[0]]
    for ln in lines[1:]:
        c = ln.split("\t")
        if len(c) > k:
            c[k] = " ".join(t for t in NOTE_TAGS if t in c[k])
        out.append("\t".join(c))
    with open(p, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(out))
    left = [ln for ln in out[1:] if len(ln.split("\t")) > k and re.sub(r"\[(대문자|정확|한줄)\]| ", "", ln.split("\t")[k])]
    if left:
        raise SystemExit(f"비고 정리 실패: {left[:3]}")
    p = os.path.join(OUT, "overlay_config.json")
    with open(p, encoding="utf-8") as f:
        t = f.read()
    good = "%LOCALAPPDATA%\\\\MaddenKR\\\\overlay\\\\ 폴더에 overlay_config.user.json을 만들어 바꿀 항목만"
    t = t.replace("같은 폴더의 overlay_config.user.json에 바꿀 항목만", good)
    if good not in t or "같은 폴더의 overlay_config.user.json" in t:
        raise SystemExit("overlay_config.json의 설명 문구가 바뀌었습니다: build.py clean_out을 맞추세요")
    json.loads(t)
    with open(p, "w", encoding="utf-8") as f:
        f.write(t)
    d = os.path.join(OUT, "licenses")
    os.makedirs(d, exist_ok=True)
    for f in LICENSE_FILES:
        shutil.copyfile(os.path.join(LICENSES, f), os.path.join(d, f))
    p = os.path.join(OUT, "THIRD_PARTY_LICENSES.txt")
    with open(p, encoding="utf-8-sig") as f:
        t = f.read()
    more = "라이선스 전문은 같은 폴더의 licenses\\ 에 있습니다(Python-3.14.txt에 libffi·bzip2·zstd 포함, OpenSSL은 Apache-2.0.txt)."
    if more not in t:
        with open(p, "w", encoding="utf-8") as f:
            f.write(t.rstrip() + "\n\n" + more + "\n")


def run(*cmd, **kw):
    print(">", " ".join(cmd), flush=True)
    r = subprocess.run(cmd, cwd=HERE, **kw)
    if r.returncode:
        raise SystemExit(f"실패({r.returncode}): {cmd}")


def build(py, env):
    for d in ("build", "dist"):
        shutil.rmtree(os.path.join(HERE, d), ignore_errors=True)
    run(py, "-m", "PyInstaller", "--noconfirm", "--clean", "--log-level", "WARN",
        "--distpath", os.path.join(HERE, "dist"), "--workpath", os.path.join(HERE, "build"), "MaddenKR_Overlay.spec", env=env)
    # exe 옆에 두는 파일(사용자가 고치거나 바꿔 끼울 수 있음)
    for f in ("overlay_config.json", "server_dict.tsv", "words_en.txt"):
        shutil.copyfile(os.path.join(HERE, "src", f), os.path.join(OUT, f))
    shutil.copyfile(os.path.join(HERE, "assets", "THIRD_PARTY_LICENSES.txt"), os.path.join(OUT, "THIRD_PARTY_LICENSES.txt"))
    with open(os.path.join(HERE, "assets", "오버레이_설명서.txt"), "rb") as f:         # 오래된 메모장에서도 깨지지 않게 UTF-8 BOM
        t = f.read().decode("utf-8-sig").replace("\r\n", "\n").replace("\n", "\r\n")
    with open(os.path.join(OUT, "오버레이_설명서.txt"), "wb") as f:
        f.write(b"\xef\xbb\xbf" + t.encode("utf-8"))


def main():
    py = sys.executable
    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    if "--repack" not in sys.argv:
        build(py, env)
    clean_out()
    # 개인·시험 기록이 섞이지 않았는지
    for bad in ("unknown.tsv", "unknown_crops", "work", "out", "overlay.log", "ocr_status.json"):
        if os.path.exists(os.path.join(OUT, bad)):
            raise SystemExit(f"배포 폴더에 개인/시험 기록이 있음: {bad}")
    zp = os.path.join(HERE, "dist", f"MaddenKR_Overlay_{VER}.zip")
    base = os.path.dirname(OUT)
    with zipfile.ZipFile(zp, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for root, _, files in os.walk(OUT):
            for f in sorted(files):
                p = os.path.join(root, f)
                z.write(p, os.path.relpath(p, base).replace(os.sep, "/"))
    size = sum(os.path.getsize(os.path.join(r, f)) for r, _, fs in os.walk(OUT) for f in fs)
    n = sum(len(fs) for _, _, fs in os.walk(OUT))
    print(f"완료: {OUT}  ({size / 1048576:.1f} MB, 파일 {n}개)")
    print(f"압축: {zp}  ({os.path.getsize(zp) / 1048576:.1f} MB)")


if __name__ == "__main__":
    main()
