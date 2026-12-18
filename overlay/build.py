"""매든 한글 오버레이 배포판 빌드(PyInstaller onedir, 인터넷 사용 없음).

    python build.py            (이 폴더에서. Python 3.14 + requirements.txt + pyinstaller==6.22.3 이 있는 가상환경)
순서: PyInstaller(src\\live.py) → 설정·사전·설명서를 exe 옆에 복사 → 개인/시험 기록 검사 → zip
결과: dist\\MaddenKR_Overlay\\ , dist\\MaddenKR_Overlay_<버전>.zip   (설치기 build_release.py 의 --overlay-zip 입력)
"""
import os
import shutil
import subprocess
import sys
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
VER = "0.2.0"
OUT = os.path.join(HERE, "dist", "MaddenKR_Overlay")


def run(*cmd, **kw):
    print(">", " ".join(cmd), flush=True)
    r = subprocess.run(cmd, cwd=HERE, **kw)
    if r.returncode:
        raise SystemExit(f"실패({r.returncode}): {cmd}")


def main():
    py = sys.executable
    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    for d in ("build", "dist"):
        shutil.rmtree(os.path.join(HERE, d), ignore_errors=True)
    run(py, "-m", "PyInstaller", "--noconfirm", "--clean", "--log-level", "WARN",
        "--distpath", os.path.join(HERE, "dist"), "--workpath", os.path.join(HERE, "build"), "MaddenKR_Overlay.spec", env=env)
    # exe 옆에 두는 파일(사용자가 고치거나 바꿔 끼울 수 있음)
    for f in ("overlay_config.json", "server_dict.tsv"):
        shutil.copyfile(os.path.join(HERE, "src", f), os.path.join(OUT, f))
    shutil.copyfile(os.path.join(HERE, "assets", "THIRD_PARTY_LICENSES.txt"), os.path.join(OUT, "THIRD_PARTY_LICENSES.txt"))
    with open(os.path.join(HERE, "assets", "오버레이_설명서.txt"), "rb") as f:         # 오래된 메모장에서도 깨지지 않게 UTF-8 BOM
        t = f.read().decode("utf-8-sig").replace("\r\n", "\n").replace("\n", "\r\n")
    with open(os.path.join(OUT, "오버레이_설명서.txt"), "wb") as f:
        f.write(b"\xef\xbb\xbf" + t.encode("utf-8"))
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
