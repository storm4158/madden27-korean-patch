"""한글 덮어쓰기 그리기(오프라인 시제품·실시간 모드 B 공용).

- 배경: 원문 박스 둘레 띠의 중앙값 색으로 박스를 칠합니다.
- 글자색: 박스 안에서 배경과 가장 다른 픽셀들의 평균(원래 글자색). 대비가 낮으면 흰색/검은색.
- 글자 크기: 원문 글자 높이(아래로 내려가는 글자 유무 보정)에서 시작해 박스 폭에 들어갈 때까지 줄입니다.
  너무 작아지면(시작 크기의 82% 미만) 82%로 두고 오른쪽으로 넘치게 그립니다(넘친 부분도 배경을 칠함).
- 여러 줄 문단은 줄 수만큼 나눠 감싸 그립니다.
- 오른쪽 한계: 같은 줄 오른쪽에 다른 글자·아이콘이 있으면(matcher가 준 OCR 이웃 limit_right, 또는 원본 그림에서
  박스 오른쪽으로 처음 나오는 글자색 픽셀) 한글이 그 앞에서 끝나게 합니다. 먼저 왼쪽 빈자리로 넓히고
  (왼쪽 이웃 limit_left·글자 픽셀 앞까지), 그래도 모자라면 시작 크기의 60%까지 더 줄입니다.
  예) GOAT 지도 'RISING STAR' 옆 빨간 X 아이콘, 'ENDS IN' 옆 남은 시간(영어 OCR이 못 읽는 '5D 5H'), 탭 줄 'PLAY'.
- 끝 표시 빼기: OCR이 알림 점(●)을 'SKILLS'' 처럼 문장 부호로 읽어 박스에 넣었으면, 그 점은 덮지 않습니다.
- 계획/그리기 분리(OV5): plan_match()가 위치·크기·색(Plan)을 정하고 draw_plan()이 그립니다. 실시간 모드 B는
  글자가 그대로인 동안 같은 Plan을 다시 써서 덮개가 프레임마다 흔들리지 않게 합니다(live.py LabelTracker).
- 겹침 정리(OV14C O5): Plan.core(원문 박스 ∪ 한글 잉크) 사이 가운데에서 이웃 덮개 여백을 잘라 그리고(resolve_rects),
  큰 덮개 → 작은 덮개 순서로 그림(겹치면 작은 쪽이 위). Plan.rect(추적·판정용)는 그대로.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache

import os

from PIL import Image, ImageDraw, ImageFont

DEFAULT_FONT = "%WINDIR%/Fonts/malgunbd.ttf"


@lru_cache(maxsize=256)
def font(path: str, px: int):
    """글꼴 파일을 엽니다. %WINDIR% 같은 환경 변수를 풀고, 없으면 윈도우 글꼴 폴더에서 같은 파일 이름을 찾고,
    그래도 없으면 맑은 고딕 → 굴림 순으로 대신 씁니다(윈도우가 C:가 아니거나 글꼴 이름이 다른 PC)."""
    px = max(6, int(px))
    path = os.path.expandvars(path or "")
    cands = [path]
    fdir = os.path.join((os.environ.get("WINDIR") or os.environ.get("SystemRoot") or ""), "Fonts")
    cands.append(os.path.join(fdir, os.path.basename(path)))
    bold = "bd" in os.path.basename(path).lower()
    cands += [os.path.join(fdir, n) for n in (("malgunbd.ttf", "gulim.ttc") if bold else ("malgun.ttf", "gulim.ttc"))]
    for c in cands:
        if c and os.path.isfile(c):
            try:
                return ImageFont.truetype(c, px)
            except OSError:
                continue
    return ImageFont.truetype(path, px)


def _median(vals):
    vals = sorted(vals)
    return vals[len(vals) // 2] if vals else 0


def sample_colors(img: Image.Image, box, pad):
    """(배경색, 글자색) 추정."""
    W, H = img.size
    x, y, w, h = [int(round(v)) for v in box]
    x0, y0, x1, y1 = max(0, x - pad), max(0, y - pad), min(W, x + w + pad), min(H, y + h + pad)
    if x1 <= x0 or y1 <= y0:
        return (0, 0, 0), (255, 255, 255)
    region = img.crop((x0, y0, x1, y1)).convert("RGB")
    rw, rh = region.size
    step = max(1, (rw + rh) // 400)
    px = region.load()
    ring = []
    for i in range(0, rw, step):
        ring.append(px[i, 0]); ring.append(px[i, rh - 1])
    for j in range(0, rh, step):
        ring.append(px[0, j]); ring.append(px[rw - 1, j])
    bg = tuple(_median([c[k] for c in ring]) for k in range(3))
    inner = region.crop((pad, pad, max(pad + 1, rw - pad), max(pad + 1, rh - pad)))
    small = inner.resize((max(1, inner.width // 3), max(1, inner.height // 3)))
    pts = list(small.getdata())
    if not pts:
        return bg, (255, 255, 255)
    pts.sort(key=lambda c: -sum((c[k] - bg[k]) ** 2 for k in range(3)))
    top = pts[:max(1, len(pts) // 8)]
    fg = tuple(sum(c[k] for c in top) // len(top) for k in range(3))
    lum = lambda c: 0.299 * c[0] + 0.587 * c[1] + 0.114 * c[2]
    if abs(lum(fg) - lum(bg)) < 60:
        fg = (0, 0, 0) if lum(bg) > 140 else (255, 255, 255)
    return bg, fg


def _wrap(text: str, f, max_w: float, nlines: int):
    """공백 기준으로 nlines 줄 안에 들어가게 나눕니다(안 되면 더 많은 줄)."""
    words = text.split(" ")
    lines, cur = [], ""
    for wd in words:
        t = (cur + " " + wd).strip()
        if f.getlength(t) <= max_w or not cur:
            cur = t
        else:
            lines.append(cur); cur = wd
    if cur:
        lines.append(cur)
    return lines


def em_factor(src_text: str) -> float:
    """OCR 박스 높이 → 한글 글꼴 크기 비율.
    영어 박스 높이는 아래로 내려가는 글자(g j p q y) 유무에 따라 달라집니다.
    있으면 박스≈0.95em, 없으면(대문자·윗글자만) 박스≈0.72em. 한글 글자 높이를 원래 대문자 높이에 맞춥니다."""
    return 0.95 if re.search(r"[gjpqy,;]", src_text or "") else 1.2


def _ink_cols(img: Image.Image, x0: int, x1: int, box, bg, fg) -> list[bool]:
    """[x0, x1) 각 열에 글자색 픽셀이 있는지(글자 높이 가운데 60% 띠, 배경보다 글자색 쪽에 가까운 픽셀 2개 이상)."""
    x, y, w, h = box
    x0 = max(0, int(x0)); x1 = min(img.width, int(x1))
    y0 = int(y + 0.2 * h); y1 = int(y + 0.8 * h)
    if x1 <= x0 or y1 <= y0:
        return []
    px = img.crop((x0, y0, x1, y1)).convert("RGB").load()
    d2 = lambda c, r: sum((c[k] - r[k]) ** 2 for k in range(3))
    far = max(900, d2(fg, bg) // 6)
    out = []
    for i in range(x1 - x0):
        hit = 0
        for j in range(y1 - y0):
            c = px[i, j]
            db = d2(c, bg)
            if db > far and d2(c, fg) < db:
                hit += 1
        out.append(hit >= 2)
    return out


def ink_limit(img: Image.Image, box, bg, fg, max_w: float):
    """박스 오른쪽 [x+w, x+max_w] 구간에서 처음 글자·아이콘 픽셀이 나오는 x(없으면 None)."""
    x, y, w, h = box
    x0 = int(x + w + max(2, 0.15 * h))
    cols = _ink_cols(img, x0, x + max_w, box, bg, fg)
    for i in range(1, len(cols)):
        if cols[i] and cols[i - 1]:
            return x0 + i - 1
    return None


def band_limit(img: Image.Image, box, bg, fg, max_w: float):
    """OV16 A3: 글자가 단색 띠·판(점수 띠 'INJURY TIMEOUT' 등) 위에 있으면 그 띠의 오른쪽 끝 x(없으면 None).
    박스 오른쪽이 처음 max(4, 0.3h)열 이상 배경색 그대로이고(띠 안), 그 뒤 [x+w, x+max_w] 안에서 배경색도 글자색도
    아닌 열이 3열 이상 이어지는 곳이 처음 나오면 그곳을 띠 끝으로 봄. 경기장 위 글자처럼 오른쪽이 처음부터 배경색이
    아니면(배경이 복잡함) None → 예전과 같음."""
    x, y, w, h = box
    x0 = max(0, int(x + w + max(2, 0.15 * h))); x1 = min(img.width, int(x + max_w))
    i = _band_run(img, (x0, int(y + 0.15 * h), x1, int(y + 0.85 * h)), bg, fg, h, False)
    return None if i is None else x0 + i


def band_limit_left(img: Image.Image, box, bg, fg, max_extra: float):
    """band_limit의 왼쪽판: 박스 왼쪽 [x-max_extra, x]에서 띠·판의 왼쪽 끝 x(없으면 None)."""
    x, y, w, h = box
    x1 = int(x - max(2, 0.15 * h)); x0 = max(0, int(x - max_extra))
    i = _band_run(img, (x0, int(y + 0.15 * h), x1, int(y + 0.85 * h)), bg, fg, h, True)
    return None if i is None else x1 - i


def _band_run(img, rect, bg, fg, h, rev: bool):
    """rect 안을 박스 쪽에서 바깥쪽으로 훑어 띠 끝까지의 열 수(없으면 None). rev=True면 오른쪽 → 왼쪽."""
    x0, y0, x1, y1 = rect
    if x1 - x0 < 6 or y1 <= y0:
        return None
    crop = img.crop((x0, y0, x1, y1)).convert("RGB")
    if rev:
        crop = crop.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
    px = crop.load()
    d2 = lambda c, r: sum((c[k] - r[k]) ** 2 for k in range(3))
    tol = max(900, d2(fg, bg) // 16)
    far = max(900, d2(fg, bg) // 6)
    ys = range(0, y1 - y0, 2 if y1 - y0 > 16 else 1)
    rows = len(ys)
    need_bg = max(4, int(0.3 * h))
    run = 0
    for i in range(x1 - x0):
        nb = ni = 0
        for j in ys:
            c = px[i, j]
            db = d2(c, bg)
            if db <= tol:
                nb += 1
            elif db > far and d2(c, fg) < db:
                ni += 1
        if i < need_bg:
            if nb < 0.85 * rows:
                return None            # 박스 바로 옆부터 배경색이 아님: 띠·판 위 글자가 아님
            continue
        other = nb < 0.5 * rows and ni < 0.3 * rows
        run = run + 1 if other else 0
        if run >= 3:
            return i - 2
    return None


def ink_limit_left(img: Image.Image, box, bg, fg, max_extra: float):
    """박스 왼쪽 [x-max_extra, x] 구간에서 오른쪽부터 보아 처음 글자·아이콘 픽셀이 끝나는 x(없으면 x-max_extra)."""
    x, y, w, h = box
    x1 = int(x - max(2, 0.15 * h)); x0 = int(x - max_extra)
    cols = _ink_cols(img, x0, x1, box, bg, fg)
    for i in range(len(cols) - 1, 0, -1):
        if cols[i] and cols[i - 1]:
            return x0 + i + 1
    return max(0, x0)


def trim_trailing_mark(img: Image.Image, box, bg, fg):
    """OCR이 알림 점(●) 같은 색 표시를 글자 끝 문장 부호(' , 등)로 읽어 박스에 넣은 경우, 그 표시를 박스에서 뺍니다.
    박스 오른쪽 끝의 작은 덩어리(글자 높이 0.7배 이하, 글자색과 다른 색)와 그 앞 빈틈(0.15배 이상)을 찾아 빈틈 앞에서 자릅니다."""
    x, y, w, h = box
    x0 = max(0, int(x)); x1 = min(img.width, int(x + w))
    y0 = int(y + 0.1 * h); y1 = int(y + 0.9 * h)
    if x1 - x0 < 4 or y1 <= y0:
        return box
    px = img.crop((x0, y0, x1, y1)).convert("RGB").load()
    d2 = lambda c, r: sum((c[k] - r[k]) ** 2 for k in range(3))
    far = max(900, d2(fg, bg) // 6)
    cols = []
    for i in range(x1 - x0):
        hits = [px[i, j] for j in range(y1 - y0) if d2(px[i, j], bg) > far]
        cols.append(hits if len(hits) >= 2 else None)
    n = len(cols)
    i = n - 1
    while i >= 0 and cols[i] is None:
        i -= 1
    mark_end = i
    pix = []
    while i >= 0 and cols[i] is not None:
        pix += cols[i]; i -= 1
    if mark_end < 0 or mark_end - i > 0.7 * h or not pix:
        return box
    mc = tuple(sum(c[k] for c in pix) / len(pix) for k in range(3))
    if d2(mc, fg) < max(2500, d2(fg, bg) / 4):     # 글자와 같은 색이면 글자의 일부로 봄
        return box
    gap_end = i
    while i >= 0 and cols[i] is None:
        i -= 1
    if gap_end - i < 0.15 * h or i < 0.5 * n:
        return box
    return (x, y, i + 1 + max(1, int(0.05 * h)), h)


def layout(text: str, box, line_boxes, font_path: str, src_text: str = "", limit_w: float | None = None):
    """(글자 크기, 줄 목록, 줄 높이) 결정. limit_w: 한 줄일 때 x에서부터 넘으면 안 되는 폭."""
    x, y, w, h = box
    n = max(1, len(line_boxes))
    lh = (sum(b[3] for b in line_boxes) / n) if line_boxes else h
    size = lh * em_factor(src_text)
    min_size = size * 0.82
    hard_min = size * 0.6
    while True:
        f = font(font_path, size)
        if n == 1:
            lines = [text]
        else:
            lines = _wrap(text, f, w, n)
        widest = max(f.getlength(t) for t in lines)
        total_h = len(lines) * size * 1.2
        fits = widest <= w * 1.02 and (n == 1 or total_h <= h + lh * 0.6)
        if fits or size <= min_size:
            if n == 1 and limit_w is not None and widest > max(w * 1.02, limit_w) and size > hard_min:
                size = max(hard_min, size * 0.95)      # 오른쪽 이웃을 덮지 않게 더 줄임
                continue
            return int(size), lines, size * 1.2
        size *= 0.93


@dataclass
class Plan:
    """한 덮개를 그리는 데 필요한 값 전부(OV5). 실시간 모드 B는 글자가 그대로인 동안 이 값을 그대로 다시 써서
    프레임마다 위치·크기·색이 흔들리지 않게 합니다."""
    rect: tuple            # 칠할 사각형 (x0, y0, x1, y1)
    fill: tuple            # 배경 RGBA
    fg: tuple              # 글자 RGBA
    size: int
    lines: list
    tx: float
    ty: float
    step: float
    font_path: str
    # OV14C(O5): 꼭 덮어야 하는 영역(x0, y0, x1, y1) = 원문 OCR 박스 ∪ 한글 글자 잉크. 여백(pad)은 이 밖.
    # 이웃 덮개와 여백끼리 겹치면 그릴 때 두 core 사이 가운데에서 잘라 냄(resolve_rects). None이면 rect 전체.
    core: tuple | None = None

    @property
    def xywh(self):
        x0, y0, x1, y1 = self.rect
        return (x0, y0, x1 - x0, y1 - y0)

    def shifted(self, dx: float, dy: float) -> "Plan":
        x0, y0, x1, y1 = self.rect
        c = self.core
        return Plan((x0 + dx, y0 + dy, x1 + dx, y1 + dy), self.fill, self.fg, self.size, self.lines,
                    self.tx + dx, self.ty + dy, self.step, self.font_path,
                    (c[0] + dx, c[1] + dy, c[2] + dx, c[3] + dy) if c else None)


def resolve_rects(plans) -> list:
    """OV14C(O5) 덮개 겹침 정리: 칠할 사각형 목록(plans와 같은 순서).
    두 덮개의 사각형이 겹치는데 꼭 덮을 영역(core)끼리는 떨어져 있으면(위아래로 붙은 줄, 나란한 탭),
    떨어진 축에서 두 core 사이 가운데를 경계로 각자의 여백만 잘라 냅니다(자기 core 안으로는 자르지 않음).
    전: 여백이 글자 높이의 25%라 위아래로 붙은 줄은 위 덮개가 아래 줄 영어 위쪽까지 칠하고, 나중에 그린 덮개가
        앞 덮개 글자를 가리기도 했음(12-17 녹화 겹침 23쌍: 'OC ZAC ROBINSON'/'OFF. COORDINATOR', 'Zero Chill 패스'/'종료까지').
    core끼리 겹치면 자르지 않고, 그리는 순서(작은 덮개를 나중에 = 위에)로 작은 쪽 글자가 보이게 합니다."""
    rects = [list(p.rect) for p in plans]
    cores = [tuple(p.core) if getattr(p, "core", None) else tuple(p.rect) for p in plans]
    n = len(plans)
    for i in range(n):
        for j in range(i + 1, n):
            a, b = rects[i], rects[j]
            if min(a[2], b[2]) <= max(a[0], b[0]) or min(a[3], b[3]) <= max(a[1], b[1]):
                continue
            ca, cb = cores[i], cores[j]
            gv = max(cb[1] - ca[3], ca[1] - cb[3])      # core 사이 세로 틈(>0이면 위아래로 떨어짐)
            gh = max(cb[0] - ca[2], ca[0] - cb[2])      # 가로 틈
            if gv < 0 and gh < 0:
                continue
            if gv >= gh:
                up, dn = (i, j) if ca[3] <= cb[1] else (j, i)
                mid = (cores[up][3] + cores[dn][1]) / 2
                rects[up][3] = min(rects[up][3], max(mid, cores[up][3]))
                rects[dn][1] = max(rects[dn][1], min(mid, cores[dn][1]))
            else:
                lf, rt = (i, j) if ca[2] <= cb[0] else (j, i)
                mid = (cores[lf][2] + cores[rt][0]) / 2
                rects[lf][2] = min(rects[lf][2], max(mid, cores[lf][2]))
                rects[rt][0] = max(rects[rt][0], min(mid, cores[rt][0]))
    return [tuple(r) for r in rects]


def draw_order(plans) -> list:
    """그리는 순서(번호 목록): 큰 덮개 먼저, 작은 덮개 나중(겹치면 작은 쪽이 위). 같은 크기면 위 → 아래."""
    area = lambda p: (p.rect[2] - p.rect[0]) * (p.rect[3] - p.rect[1])
    return sorted(range(len(plans)), key=lambda i: (-area(plans[i]), plans[i].rect[1], plans[i].rect[0]))


def draw_plan(draw: ImageDraw.ImageDraw, p: Plan, rect=None):
    draw.rectangle(list(rect or p.rect), fill=p.fill)
    f = font(p.font_path, p.size)
    ty = p.ty
    for t in p.lines:
        draw.text((p.tx, ty + p.step * 0.5), t, font=f, fill=p.fg, anchor="lm")
        ty += p.step


def draw_match(img: Image.Image, draw: ImageDraw.ImageDraw, text: str, box, line_boxes,
               font_path: str = DEFAULT_FONT, colors=None, alpha: int = 255, src_text: str = "",
               limit_right: float | None = None, limit_left: float | None = None, trim_mark: bool = False):
    p = plan_match(img, text, box, line_boxes, font_path, colors, alpha, src_text, limit_right, limit_left, trim_mark)
    draw_plan(draw, p)
    return p.xywh


def plan_match(img: Image.Image, text: str, box, line_boxes,
               font_path: str = DEFAULT_FONT, colors=None, alpha: int = 255, src_text: str = "",
               limit_right: float | None = None, limit_left: float | None = None, trim_mark: bool = False) -> Plan:
    single = len(line_boxes or [box]) <= 1
    lh = (sum(b[3] for b in line_boxes) / len(line_boxes)) if line_boxes else box[3]
    pad = max(3, int(lh * 0.25))
    bg, fg = colors or sample_colors(img, box, pad)
    if single and trim_mark:
        box = trim_trailing_mark(img, box, bg, fg)
        line_boxes = [box]
    x, y, w, h = box
    limit_x = None
    left_x = x
    if single:
        # 한계 없이 그렸을 때 넘치는 폭 안에서만 오른쪽 글자·아이콘을 찾음
        s0, l0, _ = layout(text, box, line_boxes or [box], font_path, src_text)
        need = max(font(font_path, s0).getlength(t) for t in l0)
        if need > w * 1.02:
            ink = ink_limit(img, box, bg, fg, need + pad)
            band = band_limit(img, box, bg, fg, need + pad)     # OV16 A3: 띠·판 끝을 넘지 않게
            cands = [v for v in (limit_right, ink, band) if v is not None]
            if cands:
                limit_x = min(cands) - max(3, 0.3 * h)
                short = need - (limit_x - x)
                if short > 0:
                    # 오른쪽이 막히면 왼쪽 빈자리로 넓힘(예: 탭 줄 'PLAY' 바로 오른쪽에 다음 탭)
                    lx = ink_limit_left(img, box, bg, fg, short + pad)
                    if limit_left is not None:
                        lx = max(lx, limit_left)
                    if band is not None:            # OV16 A3: 띠 위 글자면 띠 왼쪽 끝도 넘지 않게
                        bl = band_limit_left(img, box, bg, fg, short + pad)
                        if bl is not None:
                            lx = max(lx, bl)
                    left_x = min(x, lx + max(3, 0.3 * h))
    lim_w = (limit_x - left_x) if limit_x is not None else None
    size, lines, step = layout(text, box, line_boxes or [box], font_path, src_text, lim_w)
    f = font(font_path, size)
    widest = max(f.getlength(t) for t in lines)
    tx = x
    if limit_x is not None and x + widest > limit_x:
        tx = max(left_x, limit_x - widest)
    total_h = step * len(lines)
    rx0 = min(x, tx)
    rx1 = max(x + w, tx + widest)
    rect_h = max(h, total_h)
    pad_r = pad if limit_x is None else max(0, min(pad, limit_x - rx1))
    pad_l = pad if tx >= x else max(0, min(pad, tx - left_x))
    ry = y + (h - rect_h) / 2 if len(lines) == 1 else y      # 한 줄이면 원래 박스 가운데에 맞춤
    ty = y + (h - total_h) / 2 if len(lines) == 1 else y
    # OV14C(O5): 꼭 덮을 영역 = 원문 박스 ∪ 한글 글자 잉크(그릴 때와 같은 기준점 'lm')
    iy0, iy1 = y, y + h
    for k, t in enumerate(lines):
        bb = f.getbbox(t, anchor="lm")
        cy = ty + step * (k + 0.5)
        iy0 = min(iy0, cy + bb[1]); iy1 = max(iy1, cy + bb[3])
    core = (min(x, tx), max(ry - pad, iy0), max(x + w, tx + widest), min(ry + rect_h + pad, iy1))
    return Plan((rx0 - pad_l, ry - pad, rx1 + pad_r, ry + rect_h + pad), tuple(bg) + (alpha,) if len(bg) == 3 else tuple(bg),
                tuple(fg) + (255,), size, list(lines), tx, ty, step, font_path, core)


MARK_CHARS = "'`,’•●·"


def _draw_kw(m) -> dict:
    """Match에서 그리기 옵션을 뽑습니다."""
    src = (m.text or "").rstrip()
    en = (m.entry.en or "").rstrip() if getattr(m, "entry", None) else ""
    trim = bool(src) and src[-1] in MARK_CHARS and bool(en) and (en[-1].isalnum() or en[-1] == "}")
    # 끝 표시를 뺄 때는 글꼴 크기 보정(em_factor)에서도 그 문장 부호(',' 등)를 빼고 봄
    return dict(src_text=src.rstrip(MARK_CHARS) if trim else m.text, limit_right=getattr(m, "limit_right", None),
                limit_left=getattr(m, "limit_left", None), trim_mark=trim)


def render_matches(img: Image.Image, matches, font_path: str = DEFAULT_FONT, rects: list | None = None) -> Image.Image:
    """원본 위에 덮은 새 이미지(RGB)를 돌려줍니다. rects를 주면 칠한 사각형(x, y, w, h)을 위→아래 순서로 담습니다."""
    out = img.convert("RGB").copy()
    _draw_all(ImageDraw.Draw(out, "RGBA"), [plan_for(img, m, font_path) for m in matches], rects)
    return out


def _draw_all(d, plans, rects: list | None = None):
    """OV14C(O5): 겹침 정리(resolve_rects) 뒤 큰 덮개 → 작은 덮개 순서로 그림. rects에는 칠한 사각형(x, y, w, h)을 위→아래로."""
    rr = resolve_rects(plans)
    for i in draw_order(plans):
        draw_plan(d, plans[i], rr[i])
    if rects is not None:
        rects.extend((r[0], r[1], r[2] - r[0], r[3] - r[1]) for r in sorted(rr, key=lambda r: r[1]))


def plan_for(frame: Image.Image, m, font_path: str = DEFAULT_FONT) -> Plan:
    """Match 하나의 그리기 계획(위치·크기·색)."""
    return plan_match(frame, m.ko, m.box, m.line_boxes, font_path, **_draw_kw(m))


def render_plans(size, plans) -> Image.Image:
    """그리기 계획 목록을 투명 층(RGBA)에 그립니다(위 → 아래 순서)."""
    layer = Image.new("RGBA", size, (0, 0, 0, 0))
    _draw_all(ImageDraw.Draw(layer, "RGBA"), list(plans))
    return layer


def render_overlay_layer(frame: Image.Image, matches, font_path: str = DEFAULT_FONT, rects: list | None = None) -> Image.Image:
    """실시간 모드 B: 투명 배경(RGBA) 위에 덮개만 그린 층. rects를 주면 칠한 사각형(x, y, w, h)을 담습니다."""
    layer = Image.new("RGBA", frame.size, (0, 0, 0, 0))
    _draw_all(ImageDraw.Draw(layer, "RGBA"), [plan_for(frame, m, font_path) for m in matches], rects)
    return layer
