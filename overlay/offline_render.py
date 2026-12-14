"""오프라인 시제품: 캡처 PNG → OCR → 사전 매칭 → 원래 글자 위치에 한글을 덮은 PNG.

사용:
  .venv\\Scripts\\python.exe offline_render.py "C:/.../Madden NFL 27 2026-12-04 오후 1_*.png"
옵션:
  --out DIR        결과 폴더(기본 out)
  --config FILE    설정(기본 overlay_config.json)
  --compare A,B,…  비교 이미지(원본 | 결과)를 만들 파일 이름 일부(쉼표 구분)
  --no-unknown     unknown.tsv에 기록하지 않음
  --reset-unknown  기존 unknown.tsv를 비우고 새로 기록(시험용)
결과:
  out/<이름>_ko.png        원본 해상도(5120x2160)에 덮은 결과(계정 ID 영역은 모자이크)
  out/matches.tsv          덮은 항목 전체(검토용)
  out/summary.tsv          이미지별 덮음/한글 겹침/unknown 수
  out/compare_<이름>.jpg   원본 | 결과(가로 3840)
"""
from __future__ import annotations

import argparse
import glob
import os
import sys

from PIL import Image, ImageDraw

HERE = os.path.dirname(os.path.abspath(sys.executable if getattr(sys, "frozen", False) else __file__))
sys.path.insert(0, HERE)
from matcher import Matcher, UnknownStore, is_hangul_w, load_config  # noqa: E402
from ocr_core import Ocr, english_missing_message, is_english  # noqa: E402
from render import font, render_matches  # noqa: E402


def overlap(a, b) -> float:
    """b 면적 중 a와 겹치는 비율."""
    x0 = max(a[0], b[0]); y0 = max(a[1], b[1])
    x1 = min(a[0] + a[2], b[0] + b[2]); y1 = min(a[1] + a[3], b[1] + b[3])
    if x1 <= x0 or y1 <= y0:
        return 0.0
    return (x1 - x0) * (y1 - y0) / max(1.0, b[2] * b[3])


def short_name(path: str) -> str:
    n = os.path.splitext(os.path.basename(path))[0]
    return n.replace("Madden NFL 27 2026-12-04 ", "").replace("오후 ", "pm").replace(" ", "_")


def mask_privacy(img: Image.Image, zones) -> Image.Image:
    """계정 ID 표시 영역(설정 privacy_zones)을 모자이크합니다. 결과 이미지에 개인 정보가 남지 않게 합니다."""
    img = img.convert("RGB").copy()
    W, H = img.size
    for z in zones:
        box = (int(z[0] * W), int(z[1] * H), int(z[2] * W), int(z[3] * H))
        reg = img.crop(box)
        small = reg.resize((max(1, reg.width // 40), max(1, reg.height // 40)))
        img.paste(small.resize(reg.size, Image.NEAREST), box)
    return img


def make_compare(src: Image.Image, dst: Image.Image, path: str, title: str, half_w: int = 1920):
    h = round(src.height * half_w / src.width)
    a = src.convert("RGB").resize((half_w, h), Image.LANCZOS)
    b = dst.resize((half_w, h), Image.LANCZOS)
    bar = 56
    canvas = Image.new("RGB", (half_w * 2 + 8, h + bar), (24, 24, 24))
    canvas.paste(a, (0, bar)); canvas.paste(b, (half_w + 8, bar))
    d = ImageDraw.Draw(canvas)
    f = font("C:/Windows/Fonts/malgunbd.ttf", 30)
    d.text((16, bar / 2), f"원본  {title}", font=f, fill=(230, 230, 230), anchor="lm")
    d.text((half_w + 24, bar / 2), "결과(사전 매칭 → 한글 덮기)", font=f, fill=(255, 210, 90), anchor="lm")
    canvas.save(path, quality=88)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("images", nargs="+")
    ap.add_argument("--out", default=os.path.join(HERE, "out"))
    ap.add_argument("--config", default=os.path.join(HERE, "overlay_config.json"))
    ap.add_argument("--compare", default="")
    ap.add_argument("--no-unknown", action="store_true")
    ap.add_argument("--reset-unknown", action="store_true", help="기존 unknown.tsv 내용을 버리고 새로 씀(시험용)")
    a = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")

    cfg = load_config(a.config)
    files = []
    for p in a.images:
        files += sorted(glob.glob(p)) or [p]
    os.makedirs(a.out, exist_ok=True)
    m = Matcher(cfg["dict"], cfg)
    store = UnknownStore(cfg["unknown"], cfg.get("unknown_crops") or "")
    if a.reset_unknown:
        store.rows.clear(); store.dirty = True
    ocr = Ocr(cfg.get("ocr_lang", ["en-US", "en", "*"]), cfg.get("ocr_width", 2560), cfg.get("ocr_secondary", ["ko"]))
    if not is_english(ocr.lang):
        print(english_missing_message(ocr.lang))
    print(f"OCR 엔진: {ocr.label} / 사전 {len(m.entries)}개 {m.counts()}")
    comp = [c.strip() for c in a.compare.split(",") if c.strip()]

    mrows = ["image\tid\tkind\tocr_text\tdict_en\tko\tscore\tx\ty\tw\th\thangul_overlap"]
    srows = ["image\tocr_lines\tcovered\thangul_overlap\tunknown_blocks\tunknown_new\tocr_ms"]
    tot = {"cov": 0, "hg": 0, "unk": 0, "new": 0}
    for f in files:
        img = Image.open(f)
        W, H = img.size
        lines = ocr.recognize(img)
        res = m.match(lines, W, H)
        # 이미 한글인 낱말(보조 ko 엔진이 한글로 읽은 자리 포함)
        hwords = [(w.x, w.y, w.w, w.h) for ln in lines for w in ln.words if is_hangul_w(w)]
        name = short_name(f)
        rects = []
        out = render_matches(img, res.matches, cfg.get("font", "C:/Windows/Fonts/malgunbd.ttf"), rects=rects)
        nh = 0
        for mt, rc in zip(sorted(res.matches, key=lambda m: m.box[1]), rects):
            # 한글 겹침: 원문 박스 또는 실제로 칠한 한글 사각형이 기존 한글 낱말을 30% 넘게 덮음
            hov = any(overlap(mt.box, hb) > 0.3 or overlap(rc, hb) > 0.3 for hb in hwords)
            nh += hov
            x, y, w, h = [int(v) for v in mt.box]
            mrows.append("\t".join([name, mt.entry.id, mt.entry.kind, mt.text, mt.entry.en, mt.ko, f"{mt.score:.2f}",
                                    str(x), str(y), str(w), str(h), "Y" if hov else ""]))
        new = 0
        if not a.no_unknown:
            new = store.add(res.unknowns, img, source=name)
        zones = cfg.get("privacy_zones", [])
        out = mask_privacy(out, zones)
        out.save(os.path.join(a.out, f"{name}_ko.png"), compress_level=6)
        if any(c in name for c in comp):
            make_compare(mask_privacy(img, zones), out, os.path.join(a.out, f"compare_{name}.jpg"), name)
        srows.append(f"{name}\t{len(lines)}\t{len(res.matches)}\t{nh}\t{len(res.unknowns)}\t{new}\t{ocr.last_ms}")
        tot["cov"] += len(res.matches); tot["hg"] += nh; tot["unk"] += len(res.unknowns); tot["new"] += new
        print(f"{name}: 줄 {len(lines)} 덮음 {len(res.matches)} 한글겹침 {nh} unknown {len(res.unknowns)}(새 {new}) {ocr.last_ms}ms", flush=True)
    store.save()
    srows.append(f"합계\t\t{tot['cov']}\t{tot['hg']}\t{tot['unk']}\t{tot['new']}\t")
    with open(os.path.join(a.out, "matches.tsv"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(mrows) + "\n")
    with open(os.path.join(a.out, "summary.tsv"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(srows) + "\n")
    print(f"합계: 덮음 {tot['cov']} / 한글겹침 {tot['hg']} / unknown 덩어리 {tot['unk']}(새 항목 {tot['new']}) / unknown.tsv {len(store.rows)}행")


if __name__ == "__main__":
    main()
