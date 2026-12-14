"""실시간 화면 번역 뼈대(매든 서버 문구용).

동작
- 모드 B(기본): 투명·클릭 통과 오버레이를 원래 글자 위치에 덮습니다. 초당 2~4번 화면을 캡처하고,
  바뀐 영역만 OCR합니다(1/4 회색조 픽셀 비교 → 타일별 바뀐 픽셀 개수). 걸친 캐시 줄은 버리고 새로 읽으며,
  overlay.full_rescan_sec(기본 4초, 0=끔)마다 화면 전체를 다시 읽어 놓친 변화를 바로잡습니다.
  Ctrl+Alt+Y로 모드 A로 바꿀 수 있습니다.
- 모드 A(위험 최소): 단축키(기본 Ctrl+Alt+T)를 누른 순간 화면을 한 번 캡처·OCR해서
  화면 오른쪽 위에 반투명 "영어 → 한글" 목록 패널을 띄웁니다. 설정한 시간(기본 10초)이 지나거나
  다시 누르면 사라집니다. 상시 캡처를 하지 않습니다.
- 시작 모드는 overlay_config.json의 "mode"(기본 "B")이고, --mode가 있으면 그것이 우선합니다.
- 두 모드 모두 자기 창에 SetWindowDisplayAffinity(WDA_EXCLUDEFROMCAPTURE)를 걸어 캡처에서 뺍니다.
  그래서 자기가 그린 한글을 다시 읽지 않습니다. 게임은 '테두리 없는 창' 모드여야 위에 보입니다.
- 캡처는 DXGI Desktop Duplication의 '모니터' 캡처입니다(capture.py). 게임 프로세스를 열지 않습니다.
- 사전에 없는 영어 줄은 unknown.tsv에 자동으로 쌓입니다. 화면 조각 그림(unknown_crops)은 설정에 폴더를 적었을 때만
  저장합니다(배포 기본값은 빈 칸 = 저장 안 함: 계정 이름이 찍힐 수 있음).
- 배포용 exe(PyInstaller, 0.1.0)로 묶으면 설정·사전·기록 파일은 exe가 있는 폴더 기준입니다(HERE).
  영어 OCR 엔진이 없으면 시작할 때 한국어로 설치 방법을 알려 줍니다(ocr_core.english_missing_message).
- OV5(2026-12-10)
  * 매든(Madden27.exe) 창이 맨 앞일 때만 캡처·OCR하고, 매든 창 사각형 안만 읽습니다(다른 창의 글을 읽지 않음).
    매든 창이 맨 앞이 아니면 덮개를 숨기고 쉽니다. 창 함수(GetForegroundWindow·GetWindowThreadProcessId·
    GetClientRect)와 프로세스 목록만 씁니다. 설정 require_game_foreground(기본 true), game_exes.
  * LabelTracker: 같은 문구는 같은 자리에 고정해 그립니다(OCR 박스 흔들림·줄 묶음 차이로 덮개가 왔다 갔다 하던 것 수정).
    설정 overlay.stable.
  * 다시 읽는 조각 경계를 8px 격자에 맞춤(줄여 읽는 위상 차이로 박스가 흔들리던 것 줄임).
- OV6b(2026-12-14, '흔들림이 줄었지만 아직 있음' 보고)
  * 진단 기록 work\\overlay_trace.tsv(TraceLog, 설정 overlay.trace): 갱신·덮개마다 동작과 이유. 분석 work\\trace_report.py.
  * LabelTracker: 글자 비교에 윤곽 상관 추가(same_edge_ncc), 조각 OCR은 덮개를 옮기거나 다른 문구로 바꾸지 못함
    (full_authority·contest_keep: 그 자리 영어가 그대로면 전체 OCR 묶음이 기준), 같은 줄 캐시 재판정은 '연속 확인'에 안 셈,
    조각 OCR에서만 놓친 덮개는 다음 전체 OCR까지 유지(hold_until_full), 같은 문구 여러 개는 가까운 짝부터 맺음(global_pairs).

단축키(overlay_config.json의 hotkeys에서 바꿀 수 있음)
  Ctrl+Alt+T  모드 A: 지금 화면 번역(패널 띄우기/닫기)
  Ctrl+Alt+Y  모드 전환(기본 B → A, 다시 누르면 B)
  Ctrl+Alt+K  켜기/끄기
  Ctrl+Alt+U  지금 화면의 모르는 줄 강제 기록(거르기 완화)
  Ctrl+Alt+Q  끝내기

시험용 옵션(게임 없이)
  --source IMG     화면 대신 이미지 파일을 입력으로 씀
  --once           한 번 처리하고 결과 그림을 out/live_<모드>.png로 저장한 뒤 끝냄
  --scan-on-start  시작하자마자 한 번 스캔(모드 A)
  --duration SEC   SEC초 뒤 자동 종료
  --mode A|B       시작 모드(설정보다 우선)
"""
from __future__ import annotations

import argparse
import ctypes
import datetime
import os
import sys
import time
from ctypes import POINTER, WINFUNCTYPE, byref, c_int, c_void_p, sizeof
from ctypes import wintypes as w

VERSION = "0.1.0"
FROZEN = bool(getattr(sys, "frozen", False))
# 배포용 exe(PyInstaller)에서는 __file__이 _internal 안을 가리키므로, 설정·사전·기록은 exe가 있는 폴더 기준으로 둡니다.
HERE = os.path.dirname(os.path.abspath(sys.executable if FROZEN else __file__))
sys.path.insert(0, HERE)

user32 = ctypes.WinDLL("user32", use_last_error=True)
gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

# 좌표를 실제 픽셀(5120x2160)로 받기 위해 모니터별 DPI 인식(v2)을 켭니다. 배율 150%에서도 캡처·창 좌표가 일치합니다.
try:
    user32.SetProcessDpiAwarenessContext(c_void_p(-4))
except Exception:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageMath, ImageStat  # noqa: E402

from capture import make_capture  # noqa: E402
from matcher import Matcher, UnknownStore, load_config  # noqa: E402
from ocr_core import Ocr, OcrUnavailable, english_missing_message, is_english  # noqa: E402
from render import font, plan_for, render_overlay_layer, render_plans  # noqa: E402

# ---------------------------------------------------------------- Win32 상수·구조체
WS_POPUP = 0x80000000
WS_EX_LAYERED, WS_EX_TRANSPARENT, WS_EX_TOPMOST = 0x80000, 0x20, 0x8
WS_EX_TOOLWINDOW, WS_EX_NOACTIVATE = 0x80, 0x08000000
WDA_EXCLUDEFROMCAPTURE = 0x11
SW_HIDE, SW_SHOWNOACTIVATE = 0, 4
WM_HOTKEY, WM_TIMER, WM_QUIT, WM_DESTROY = 0x0312, 0x0113, 0x0012, 0x0002
ULW_ALPHA, AC_SRC_OVER, AC_SRC_ALPHA = 2, 0, 1
MOD = {"alt": 1, "ctrl": 2, "shift": 4, "win": 8}
MOD_NOREPEAT = 0x4000
LRESULT = ctypes.c_ssize_t
WNDPROC = WINFUNCTYPE(LRESULT, w.HWND, w.UINT, w.WPARAM, w.LPARAM)


class WNDCLASSW(ctypes.Structure):
    _fields_ = [("style", w.UINT), ("lpfnWndProc", WNDPROC), ("cbClsExtra", c_int), ("cbWndExtra", c_int),
                ("hInstance", w.HINSTANCE), ("hIcon", w.HICON), ("hCursor", c_void_p), ("hbrBackground", w.HBRUSH),
                ("lpszMenuName", w.LPCWSTR), ("lpszClassName", w.LPCWSTR)]


class BLENDFUNCTION(ctypes.Structure):
    _fields_ = [("BlendOp", ctypes.c_ubyte), ("BlendFlags", ctypes.c_ubyte), ("SourceConstantAlpha", ctypes.c_ubyte),
                ("AlphaFormat", ctypes.c_ubyte)]


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("biSize", w.DWORD), ("biWidth", w.LONG), ("biHeight", w.LONG), ("biPlanes", w.WORD),
                ("biBitCount", w.WORD), ("biCompression", w.DWORD), ("biSizeImage", w.DWORD),
                ("biXPelsPerMeter", w.LONG), ("biYPelsPerMeter", w.LONG), ("biClrUsed", w.DWORD), ("biClrImportant", w.DWORD)]


user32.DefWindowProcW.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM]
user32.DefWindowProcW.restype = LRESULT
user32.CreateWindowExW.argtypes = [w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD, c_int, c_int, c_int, c_int,
                                   w.HWND, w.HMENU, w.HINSTANCE, w.LPVOID]
user32.CreateWindowExW.restype = w.HWND
user32.UpdateLayeredWindow.argtypes = [w.HWND, w.HDC, POINTER(w.POINT), POINTER(w.SIZE), w.HDC, POINTER(w.POINT),
                                       w.COLORREF, POINTER(BLENDFUNCTION), w.DWORD]
user32.SetWindowDisplayAffinity.argtypes = [w.HWND, w.DWORD]
user32.GetWindowDisplayAffinity.argtypes = [w.HWND, POINTER(w.DWORD)]
user32.SetTimer.argtypes = [w.HWND, ctypes.c_size_t, w.UINT, c_void_p]
user32.SetTimer.restype = ctypes.c_size_t
user32.KillTimer.argtypes = [w.HWND, ctypes.c_size_t]
gdi32.CreateDIBSection.argtypes = [w.HDC, c_void_p, w.UINT, POINTER(c_void_p), w.HANDLE, w.DWORD]
gdi32.CreateDIBSection.restype = w.HBITMAP
gdi32.SelectObject.argtypes = [w.HDC, w.HGDIOBJ]
gdi32.SelectObject.restype = w.HGDIOBJ
gdi32.DeleteObject.argtypes = [w.HGDIOBJ]
gdi32.CreateCompatibleDC.argtypes = [w.HDC]
gdi32.CreateCompatibleDC.restype = w.HDC
gdi32.DeleteDC.argtypes = [w.HDC]
user32.GetDC.restype = w.HDC
user32.ReleaseDC.argtypes = [w.HWND, w.HDC]
user32.GetForegroundWindow.restype = w.HWND
user32.GetAncestor.argtypes = [w.HWND, w.UINT]
user32.GetAncestor.restype = w.HWND
user32.GetWindowThreadProcessId.argtypes = [w.HWND, POINTER(w.DWORD)]
user32.GetWindowThreadProcessId.restype = w.DWORD
user32.GetClientRect.argtypes = [w.HWND, POINTER(w.RECT)]
user32.ClientToScreen.argtypes = [w.HWND, POINTER(w.POINT)]
user32.IsIconic.argtypes = [w.HWND]


@WNDPROC
def _wndproc(hwnd, msg, wp, lp):
    return user32.DefWindowProcW(hwnd, msg, wp, lp)


_CLASS = "MaddenKoOverlay"


def _register_class():
    wc = WNDCLASSW()
    wc.lpfnWndProc = _wndproc
    wc.hInstance = kernel32.GetModuleHandleW(None)
    wc.lpszClassName = _CLASS
    user32.RegisterClassW(byref(wc))


class LayeredWindow:
    """투명·클릭 통과·최상위·포커스 안 가져감·캡처 제외 창. 내용은 RGBA 그림으로 통째로 바꿉니다."""

    def __init__(self, title: str):
        ex = WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE
        self.hwnd = user32.CreateWindowExW(ex, _CLASS, title, WS_POPUP, 0, 0, 1, 1, None, None,
                                           kernel32.GetModuleHandleW(None), None)
        if not self.hwnd:
            raise OSError(f"창 만들기 실패: {ctypes.get_last_error()}")
        ok = user32.SetWindowDisplayAffinity(self.hwnd, WDA_EXCLUDEFROMCAPTURE)
        self.excluded = bool(ok)
        if not ok:
            print(f"[경고] WDA_EXCLUDEFROMCAPTURE 실패(오류 {ctypes.get_last_error()}). Windows 10 2004 이상이 필요합니다.", flush=True)
        self.visible = False

    def affinity(self) -> int:
        v = w.DWORD()
        user32.GetWindowDisplayAffinity(self.hwnd, byref(v))
        return v.value

    def show_image(self, img: Image.Image, x: int, y: int):
        """RGBA 그림을 (x, y)에 그립니다(픽셀 단위 알파)."""
        img = img.convert("RGBA")
        r, g, b, a = img.split()
        # UpdateLayeredWindow는 '미리 곱한 알파(premultiplied)'를 요구합니다.
        r, g, b = (ImageChops.multiply(c, a) for c in (r, g, b))
        data = Image.merge("RGBA", (b, g, r, a)).tobytes()  # 메모리 순서 BGRA
        W, H = img.size
        bi = BITMAPINFOHEADER(sizeof(BITMAPINFOHEADER), W, -H, 1, 32, 0, 0, 0, 0, 0, 0)
        bits = c_void_p()
        sdc = user32.GetDC(None)
        mdc = gdi32.CreateCompatibleDC(sdc)
        bmp = gdi32.CreateDIBSection(sdc, byref(bi), 0, byref(bits), None, 0)
        ctypes.memmove(bits, data, len(data))
        old = gdi32.SelectObject(mdc, bmp)
        blend = BLENDFUNCTION(AC_SRC_OVER, 0, 255, AC_SRC_ALPHA)
        user32.UpdateLayeredWindow(self.hwnd, sdc, byref(w.POINT(x, y)), byref(w.SIZE(W, H)), mdc,
                                   byref(w.POINT(0, 0)), 0, byref(blend), ULW_ALPHA)
        gdi32.SelectObject(mdc, old); gdi32.DeleteObject(bmp); gdi32.DeleteDC(mdc); user32.ReleaseDC(None, sdc)
        user32.ShowWindow(self.hwnd, SW_SHOWNOACTIVATE)
        self.visible = True

    def hide(self):
        user32.ShowWindow(self.hwnd, SW_HIDE)
        self.visible = False


# ---------------------------------------------------------------- 패널(모드 A) 그리기
def render_panel(matches, unknown_n: int, cfg: dict, status: str = "") -> Image.Image:
    p = cfg.get("panel", {})
    width = p.get("width", 1150); fpx = p.get("font_px", 34); alpha = p.get("alpha", 215)
    max_rows = p.get("max_rows", 24)
    f_en = font(cfg.get("font_regular", "C:/Windows/Fonts/malgun.ttf"), int(fpx * 0.72))
    f_ko = font(cfg.get("font", "C:/Windows/Fonts/malgunbd.ttf"), fpx)
    f_head = font(cfg.get("font", "C:/Windows/Fonts/malgunbd.ttf"), int(fpx * 0.8))
    rows, seen = [], set()
    for m in sorted(matches, key=lambda m: (m.box[1], m.box[0])):
        k = (m.entry.id, m.ko)
        if k in seen:
            continue
        seen.add(k); rows.append(m)
    rows = rows[:max_rows]
    pad = int(fpx * 0.6)
    tmp = ImageDraw.Draw(Image.new("RGBA", (1, 1)))

    def wrap(t, f, maxw):
        out, cur = [], ""
        for ch in t.split(" "):
            nxt = (cur + " " + ch).strip()
            if tmp.textlength(nxt, font=f) <= maxw or not cur:
                cur = nxt
            else:
                out.append(cur); cur = ch
        return out + ([cur] if cur else [])

    inner = width - 2 * pad
    items = []
    for m in rows:
        en = wrap(m.text if m.entry.kind == "template" else m.entry.en, f_en, inner)
        ko = wrap(m.ko, f_ko, inner)
        items.append((en, ko))
    h = pad * 2 + int(fpx * 1.3)
    for en, ko in items:
        h += len(en) * int(fpx * 0.95) + len(ko) * int(fpx * 1.3) + int(pad * 0.6)
    if not items:
        h += int(fpx * 1.4)
    img = Image.new("RGBA", (width, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([0, 0, width - 1, h - 1], radius=int(fpx * 0.5), fill=(16, 18, 26, alpha),
                        outline=(255, 200, 80, 200), width=2)
    y = pad
    d.text((pad, y), f"영어 → 한글  ({len(rows)}개, 모르는 줄 {unknown_n}개 기록){status}", font=f_head,
           fill=(255, 200, 80, 255))
    y += int(fpx * 1.3)
    for en, ko in items:
        for t in en:
            d.text((pad, y), t, font=f_en, fill=(170, 175, 190, 255)); y += int(fpx * 0.95)
        for t in ko:
            d.text((pad, y), t, font=f_ko, fill=(255, 255, 255, 255)); y += int(fpx * 1.3)
        y += int(pad * 0.6)
    if not items:
        d.text((pad, y), "사전에 맞는 문구가 없습니다.", font=f_ko, fill=(220, 220, 220, 255))
    return img


# ---------------------------------------------------------------- 바뀐 영역 찾기(모드 B)
def changed_regions(prev: Image.Image | None, cur: Image.Image, tile: int, thr: int, min_tiles: int,
                    scale: int = 4, min_px: int = 3, full_ratio: float = 0.6):
    """바뀐 영역 찾기. (사각형 목록(화면 좌표), 비교용 작은 그림, 바뀐 타일 비율)을 돌려줍니다.

    2026-12-05 STALE 수정: 예전에는 화면을 타일(128px) 하나당 한 점으로 평균 내서 비교했습니다. 그러면 같은 상자 안에서
    길이가 비슷한 영어 문단끼리 바뀔 때(TRUCKING ↔ STIFF ARM 설명) 타일 평균이 거의 같아 '안 바뀜'으로 보고,
    묵은 번역이 그대로 남았습니다. 이제는
    - 1/scale(기본 1/4) 회색조 그림을 픽셀마다 비교해(차이 > thr) 바뀐 픽셀을 찾고,
    - 타일 안에 바뀐 픽셀이 min_px개 이상이면 그 타일을 바뀜으로 봅니다(평균이 아니라 개수: 글자 한 줄만 바뀌어도 잡힘).
    - 바뀐 타일이 전체의 full_ratio(기본 60%)를 넘으면(움직이는 배경·화면 전환) 작은 사각형 여러 개 대신 화면 전체 하나로 돌려줍니다.
    """
    W, H = cur.size
    s = max(1, int(scale))
    g = cur.convert("L")
    small = g.reduce(s) if s > 1 else g
    full = [(0, 0, W, H)]
    if prev is None or prev.size != small.size:
        return full, small, 1.0
    t = max(1, int(tile) // s)                     # 작은 그림에서 타일 한 변
    ts = t * s                                     # 화면에서 타일 한 변
    sw, sh = -(-small.width // t), -(-small.height // t)
    diff = ImageChops.difference(prev, small).point(lambda v: 1 if v > thr else 0)
    if diff.getbbox() is None:
        return [], small, 0.0
    grid = Image.new("L", (sw * t, sh * t), 0)
    grid.paste(diff, (0, 0))
    cnt = grid.convert("F").reduce(t)              # 타일별 바뀐 픽셀 비율(0~1)
    need = (max(1, min_px) - 0.5) / (t * t)
    cp = cnt.load()
    on = {(i, j) for j in range(sh) for i in range(sw) if cp[i, j] >= need}
    ratio = len(on) / (sw * sh)
    if not on:
        return [], small, 0.0
    if ratio > full_ratio:
        return full, small, ratio
    seen = set(); rects = []
    for (i, j) in sorted(on, key=lambda p: (p[1], p[0])):
        if (i, j) in seen:
            continue
        stack = [(i, j)]; seen.add((i, j)); x0 = x1 = i; y0 = y1 = j; n = 0
        while stack:
            a, b = stack.pop(); n += 1
            x0, x1, y0, y1 = min(x0, a), max(x1, a), min(y0, b), max(y1, b)
            for da in (-1, 0, 1):
                for db in (-1, 0, 1):
                    c = (a + da, b + db)
                    if c in on and c not in seen:
                        seen.add(c); stack.append(c)
        if n >= min_tiles:
            m = 1   # 글자가 타일 경계에 걸쳐도 잘리지 않게 한 칸 넓힘
            rects.append((max(0, (x0 - m) * ts), max(0, (y0 - m) * ts),
                          min(W, (x1 + 1 + m) * ts), min(H, (y1 + 1 + m) * ts)))
    return rects, small, ratio


def _hits(box, r) -> bool:
    """줄 박스(x, y, w, h)가 사각형 r(x0, y0, x1, y1)과 조금이라도 겹치는지."""
    x, y, w_, h = box
    return x < r[2] and x + w_ > r[0] and y < r[3] and y + h > r[1]


def expand_rects(rects, lines, W: int, H: int, pad: int = 6):
    """다시 읽을 사각형을 걸친 캐시 줄까지 넓히고(그 줄 전체를 새로 읽게), 겹치는 사각형은 합칩니다.
    걸친 줄을 지우기만 하고 사각형 밖 부분을 안 읽으면 그 줄이 잘려서 읽히기 때문입니다."""
    out = []
    for r in rects:
        r = list(r)
        for _ in range(4):
            grown = False
            for ln in lines:
                if _hits(ln.box, r):
                    x, y, w_, h = ln.box
                    nr = [max(0, min(r[0], int(x) - pad)), max(0, min(r[1], int(y) - pad)),
                          min(W, max(r[2], int(x + w_ + 1) + pad)), min(H, max(r[3], int(y + h + 1) + pad))]
                    if nr != r:
                        r = nr; grown = True
            if not grown:
                break
        out.append(tuple(r))
    merged = True
    while merged and len(out) > 1:          # 겹치는 사각형 합치기(같은 곳을 두 번 OCR하지 않게)
        merged = False
        for i in range(len(out)):
            for j in range(i + 1, len(out)):
                a, b = out[i], out[j]
                if a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]:
                    out[i] = (min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3]))
                    del out[j]; merged = True
                    break
            if merged:
                break
    # OV5: 조각 경계를 8px 격자에 맞춤. OCR은 1/2로 줄여 읽는데, 조각 시작이 홀수 픽셀이면 줄이는 위상이 달라져
    # 같은 글자의 박스가 읽을 때마다 몇 픽셀씩 흔들렸음.
    al = 8
    return [(max(0, r[0] // al * al), max(0, r[1] // al * al), min(W, -(-r[2] // al) * al), min(H, -(-r[3] // al) * al))
            for r in out]


# ---------------------------------------------------------------- 본체
def parse_hotkey(s: str):
    parts = [p.strip().lower() for p in s.split("+")]
    mods = MOD_NOREPEAT
    vk = 0
    for p in parts:
        if p in MOD:
            mods |= MOD[p]
        elif len(p) == 1:
            vk = ord(p.upper())
        elif p.startswith("f") and p[1:].isdigit():
            vk = 0x70 + int(p[1:]) - 1
    return mods, vk


# --- 게임 대기/자동 종료 (프로세스 이름 목록만 읽음: 게임 메모리·파일은 건드리지 않음)
GAME_EXES = ("madden27.exe", "madden27_trial.exe")


def game_pids(exes=GAME_EXES) -> set:
    """실행 파일 이름이 exes인 프로세스 번호 집합. Toolhelp 스냅샷(프로세스 목록)만 읽고 게임 프로세스는 열지 않습니다."""
    import ctypes.wintypes as wt

    class PE(ctypes.Structure):
        _fields_ = [("dwSize", wt.DWORD), ("cntUsage", wt.DWORD), ("th32ProcessID", wt.DWORD),
                    ("th32DefaultHeapID", ctypes.c_void_p), ("th32ModuleID", wt.DWORD), ("cntThreads", wt.DWORD),
                    ("th32ParentProcessID", wt.DWORD), ("pcPriClassBase", ctypes.c_long), ("dwFlags", wt.DWORD),
                    ("szExeFile", ctypes.c_wchar * 260)]
    names = {e.lower() for e in exes}
    k32 = ctypes.windll.kernel32
    k32.CreateToolhelp32Snapshot.restype = ctypes.c_void_p
    snap = k32.CreateToolhelp32Snapshot(0x2, 0)
    out = set()
    if not snap or snap == ctypes.c_void_p(-1).value:
        return out
    try:
        e = PE(); e.dwSize = ctypes.sizeof(PE)
        ok = k32.Process32FirstW(ctypes.c_void_p(snap), ctypes.byref(e))
        while ok:
            if e.szExeFile.lower() in names:
                out.add(int(e.th32ProcessID))
            ok = k32.Process32NextW(ctypes.c_void_p(snap), ctypes.byref(e))
        return out
    finally:
        k32.CloseHandle(ctypes.c_void_p(snap))


def game_running() -> bool:
    return bool(game_pids())


class GameWindow:
    """매든 창이 맨 앞(포커스)인지, 그 창의 화면 사각형이 어디인지 알아냅니다(OV5 2026-12-10).
    표준 창 함수만 씁니다: GetForegroundWindow → GetWindowThreadProcessId(창 → 프로세스 번호) →
    프로세스 번호가 매든 실행 파일의 것인지(프로세스 목록 스냅샷), GetClientRect + ClientToScreen(창 사각형).
    게임 프로세스를 열거나 메모리를 읽거나 무언가를 주입하지 않습니다."""
    GA_ROOT = 2

    def __init__(self, exes=GAME_EXES):
        self.exes = tuple(exes)
        self.pids: set = set()
        self.t_pids = 0.0

    def foreground_rect(self):
        """매든 창이 맨 앞이면 클라이언트 영역의 화면 좌표 (x0, y0, x1, y1), 아니면 None."""
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return None
        hwnd = user32.GetAncestor(hwnd, self.GA_ROOT) or hwnd
        pid = w.DWORD()
        user32.GetWindowThreadProcessId(hwnd, byref(pid))
        if pid.value not in self.pids and time.time() - self.t_pids > 2.0:
            self.pids = game_pids(self.exes); self.t_pids = time.time()
        if pid.value not in self.pids or user32.IsIconic(hwnd):
            return None
        rc = w.RECT()
        if not user32.GetClientRect(hwnd, byref(rc)):
            return None
        pt = w.POINT(0, 0)
        user32.ClientToScreen(hwnd, byref(pt))
        if rc.right <= 0 or rc.bottom <= 0:
            return None
        return (pt.x, pt.y, pt.x + rc.right, pt.y + rc.bottom)


# ---------------------------------------------------------------- 덮개 고정(모드 B, OV5)
def _iou(a, b) -> float:
    x0 = max(a[0], b[0]); y0 = max(a[1], b[1])
    x1 = min(a[0] + a[2], b[0] + b[2]); y1 = min(a[1] + a[3], b[1] + b[3])
    if x1 <= x0 or y1 <= y0:
        return 0.0
    i = (x1 - x0) * (y1 - y0)
    return i / max(1.0, a[2] * a[3] + b[2] * b[3] - i)


def _rect_overlap(a, b) -> float:
    """두 사각형(x0, y0, x1, y1) 겹친 넓이 / 작은 쪽 넓이."""
    x0 = max(a[0], b[0]); y0 = max(a[1], b[1]); x1 = min(a[2], b[2]); y1 = min(a[3], b[3])
    if x1 <= x0 or y1 <= y0:
        return 0.0
    return (x1 - x0) * (y1 - y0) / max(1.0, min((a[2] - a[0]) * (a[3] - a[1]), (b[2] - b[0]) * (b[3] - b[1])))


def _covered(a, b) -> float:
    """사각형 a(x0, y0, x1, y1) 중 b에 덮인 비율."""
    x0 = max(a[0], b[0]); y0 = max(a[1], b[1]); x1 = min(a[2], b[2]); y1 = min(a[3], b[3])
    if x1 <= x0 or y1 <= y0:
        return 0.0
    return (x1 - x0) * (y1 - y0) / max(1.0, (a[2] - a[0]) * (a[3] - a[1]))


class TraceLog:
    """덮개 진단 기록(OV6b 2026-12-14). 갱신마다 그린 덮개 하나당 한 줄(TSV)을 work\\overlay_trace.tsv에 씁니다.

    - 쓰는 것: 시각, 갱신 종류, 덮개 번호(tid), 사전 키(사전 id + 한글의 짧은 해시), 그린 사각형·글자 크기·줄 수,
      동작(new/kept/wait/moved/held/dropped/blocked)과 이유, 그 덮개를 만든 OCR 박스, 쉼·다시 시작 같은 사건.
    - 쓰지 않는 것: OCR 원문·한글 문장 자체(계정 이름 등 개인 정보가 섞일 수 있음). 키는 id#해시라 글을 되살릴 수 없음.
    - 비용: 갱신 한 번에 수~수십 줄 문자열을 64KB 버퍼에 모아 1초마다 한 번 디스크에 씀(OCR 100ms대에 비해 무시할 만함).
    - 크기 제한: max_mb를 넘으면 overlay_trace.tsv → .1 → .2 … (keep개까지) 로 돌림.
    설정 overlay.trace {enabled(기본 true), path, max_mb(기본 16), keep(기본 2)}."""
    HEADER = ("t\twall\ttick\tev\trefresh\ttid\tkey\taction\treason\tx\ty\tw\th\tsize\tnl\tox\toy\tow\toh\textra\n")

    def __init__(self, path: str | None, max_mb: float = 8, keep: int = 2, enabled: bool = True):
        self.path = path
        self.enabled = bool(enabled and path)
        self.max_bytes = int(max(0.1, float(max_mb)) * 1024 * 1024)
        self.keep = max(1, int(keep))
        self.f = None
        self.size = 0
        self.t_flush = 0.0
        self.buf: list[str] = []

    @staticmethod
    def key(k) -> str:
        """(사전 id, 한글) → 'S038#3fa2'. 한글 문장 자체는 기록하지 않음(틀 항목은 이름이 들어갈 수 있음)."""
        import zlib
        eid, ko = k
        return f"{eid}#{zlib.crc32((ko or '').encode('utf-8')) & 0xffff:04x}"

    def _open(self):
        os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
        self.size = os.path.getsize(self.path) if os.path.exists(self.path) else 0
        if self.size >= self.max_bytes:
            self._rotate()
        self.f = open(self.path, "a", encoding="utf-8", newline="\n", buffering=1 << 16)
        if self.size == 0:
            self.f.write(self.HEADER); self.size += len(self.HEADER)

    def _rotate(self):
        if self.f:
            self.f.close(); self.f = None
        for i in range(self.keep, 0, -1):
            src = self.path if i == 1 else f"{self.path}.{i - 1}"
            dst = f"{self.path}.{i}"
            try:
                if os.path.exists(src):
                    os.replace(src, dst)
            except OSError:
                pass
        self.size = 0

    def row(self, t, tick, ev, refresh="", tid="", key="", action="", reason="", rect=None, size="", nl="",
            ocr=None, extra=""):
        if not self.enabled:
            return
        r = ("", "", "", "") if rect is None else tuple(int(round(v)) for v in rect)
        o = ("", "", "", "") if ocr is None else tuple(int(round(v)) for v in ocr)
        now = time.time()
        wall = datetime.datetime.fromtimestamp(now).strftime("%H:%M:%S.%f")[:-3]
        self.buf.append(f"{t:.3f}\t{wall}\t{tick}\t{ev}\t{refresh}\t{tid}\t{key}\t{action}\t{reason}\t"
                        f"{r[0]}\t{r[1]}\t{r[2]}\t{r[3]}\t{size}\t{nl}\t{o[0]}\t{o[1]}\t{o[2]}\t{o[3]}\t{extra}\n")

    def flush(self, force: bool = False):
        """모은 줄을 파일에 씀(1초에 한 번, force면 바로)."""
        if not self.enabled or not self.buf:
            return
        now = time.monotonic()
        if not force and now - self.t_flush < 1.0:
            return
        self.t_flush = now
        try:
            if self.f is None:
                self._open()
            data = "".join(self.buf); self.buf = []
            if self.size + len(data) > self.max_bytes:
                self._rotate(); self._open()
            self.f.write(data); self.f.flush(); self.size += len(data)
        except OSError as e:          # 기록 실패는 번역을 멈추지 않음
            print(f"[기록] 진단 기록 실패, 끔: {e}", flush=True)
            self.enabled = False; self.buf = []

    def close(self):
        self.flush(force=True)
        if self.f:
            self.f.close(); self.f = None


class _Track:
    __slots__ = ("key", "box", "plan", "mask", "mbox", "light", "mid", "mean", "miss", "pend", "pend_n", "hidden", "born",
                 "tid", "full", "miss_t", "fmiss", "gray")


class LabelTracker:
    """덮개가 제자리에 있게 붙잡는 장치(OV5 2026-12-10, '덮개가 왔다 갔다' 수정).

    원인: 모드 B는 바뀐 곳만 조각으로 다시 OCR하고 4초마다 화면 전체를 다시 읽습니다. 조각 OCR과 전체 OCR은
    같은 글자라도 박스가 몇 픽셀 다르고, 줄을 묶는 방식(한 줄/두 줄, 앞 체크 상자 포함 여부)도 달라집니다.
    또 그릴 때마다 원본 그림에서 배경색·오른쪽 글자 한계를 새로 재서(경기 중에는 뒤 배경이 움직임) 글자 크기와
    시작 위치가 바뀌었습니다. 그래서 같은 문구의 한글이 매 갱신마다 좌우·위아래로 움직였습니다.

    고침: 같은 사전 항목·같은 한글이 거의 같은 자리(글자 높이 기준 작은 차이)에서 다시 잡히면 처음 정한 그리기 계획
    (위치·크기·색)을 그대로 씁니다. 크게 움직인 것처럼 보이면
      - 원래 자리의 영어 글자 픽셀이 그대로면(= 진짜로 움직이지 않음, OCR 묶음만 달라짐) confirm_ticks번 연속으로
        새 자리가 나올 때만 옮기고,
      - 원래 자리 글자가 바뀌었으면 바로 옮깁니다.
    이번 갱신에 안 잡힌 덮개는 원래 자리 글자 픽셀이 그대로일 때만 hold_ticks번까지 남겨 둡니다(깜빡임 방지).
    글자가 바뀌면 바로 지우므로 묵은 번역(STALE)은 생기지 않습니다."""

    def __init__(self, cfg: dict | None = None):
        c = cfg or {}
        self.enabled = c.get("enabled", True)
        self.move_frac = c.get("move_frac", 0.5)        # 글자 높이 대비: 이보다 작게 움직이면 흔들림으로 봄
        self.move_px = c.get("move_px", 8)
        self.size_frac = c.get("size_frac", 0.25)
        self.hold = c.get("hold_ticks", 2)
        self.confirm = c.get("confirm_ticks", 2)
        self.keep_ratio = c.get("same_ink", 0.9)        # 원래 글자 픽셀이 이 비율 이상 그대로면 '그대로'
        self.same_edge = c.get("same_edge_ncc", 0.7)    # OV6b: 또는 원래 조각과 윤곽(가장자리) 상관이 이 이상이면 '그대로'(0=끔)
        # OV6b(2026-12-14): 전체 OCR 줄 묶음을 기준으로(조각 OCR 묶음 차이로 옮기거나 바꾸지 않음), 조각 OCR에서만
        # 놓친 덮개는 다음 전체 OCR까지 유지
        self.authority = c.get("full_authority", True)
        self.contest = c.get("contest_keep", True)
        self.hold_full = c.get("hold_until_full", True)
        self.hold_full_sec = c.get("hold_full_sec", 6.0)
        self.global_pairs = c.get("global_pairs", True)
        self.tracks: list[_Track] = []
        self.stats = {}
        self.events = []
        self.next_tid = 0

    def reset(self):
        self.tracks = []; self.cpend = []

    def busy(self) -> bool:
        """남겨 둔(이번에 안 잡힌) 덮개나 옮길지 기다리는 덮개가 있음 → 화면이 그대로여도 다음 갱신에 다시 판정해야 함."""
        # 다음 전체 OCR을 기다리며 남겨 둔 덮개(wait-full)는 다시 판정해도 결과가 같으므로 빼고 셈(전체 OCR은 주기대로 옴)
        # 옮길지 기다리는 덮개(pend)도 빼고 셈: 다시 판정해도 새 OCR이 없으면 확인 횟수가 늘지 않음(OV6b)
        return any(0 < t.miss <= self.hold for t in self.tracks)

    # --- 글자 픽셀(잉크) 비교
    @staticmethod
    def _mask(frame, box, light: bool, mid: float):
        """(글자 픽셀 지도, 영역, 영역 평균 밝기)."""
        x, y, w_, h = box
        b = (max(0, int(x)), max(0, int(y)), min(frame.width, int(x + w_ + 1)), min(frame.height, int(y + h + 1)))
        if b[2] - b[0] < 2 or b[3] - b[1] < 2:
            return None, b, 0.0
        g = frame.crop(b).convert("L")
        m = g.point(lambda v: 255 if (v > mid) == light else 0)
        return m, b, ImageStat.Stat(g).mean[0]

    def _make_ref(self, t: _Track, frame):
        fg, bg = t.plan.fg, t.plan.fill
        lum = lambda c: 0.299 * c[0] + 0.587 * c[1] + 0.114 * c[2]
        lf, lb = lum(fg), lum(bg)
        t.mask = None; t.gray = None
        x, y, w_, h = t.box
        t.mbox = (max(0, int(x)), max(0, int(y)), min(frame.width, int(x + w_ + 1)), min(frame.height, int(y + h + 1)))
        if t.mbox[2] - t.mbox[0] >= 4 and t.mbox[3] - t.mbox[1] >= 4 and self.same_edge > 0:
            t.gray = frame.crop(t.mbox).convert("L").filter(ImageFilter.FIND_EDGES)
        if abs(lf - lb) < 25:
            return
        t.light = lf > lb; t.mid = (lf + lb) / 2
        t.mask, t.mbox, t.mean = self._mask(frame, t.box, t.light, t.mid)

    @staticmethod
    def _ncc(a, b) -> float:
        """두 조각의 정규화 상관(-1~1). 밝기·대비가 통째로 바뀌어도 같은 그림이면 1에 가까움."""
        sa, sb = ImageStat.Stat(a), ImageStat.Stat(b)
        va, vb = sa.var[0], sb.var[0]
        if va <= 4 or vb <= 4:
            return 0.0
        p = ImageMath.lambda_eval(lambda e: e["a"] * e["b"], a=a.convert("F"), b=b.convert("F"))
        eab = p.resize((1, 1), Image.Resampling.BOX).getpixel((0, 0))     # 평균(F 그림은 ImageStat이 부정확)
        return (eab - sa.mean[0] * sb.mean[0]) / (va * vb) ** 0.5

    def _unchanged(self, t: _Track, frame) -> bool:
        """처음 잡을 때의 영어 글자가 지금도 그 자리에 그대로 있는지."""
        g = None
        if t.mask is not None:
            ref_n = t.mask.histogram()[255]
            if ref_n >= 15:
                g = frame.crop(t.mbox).convert("L")
                mid = t.mid + (ImageStat.Stat(g).mean[0] - t.mean)     # 영역 전체가 밝아지거나 어두워진 만큼 문턱도 옮김(배경 연출)
                cur = g.point(lambda v: 255 if (v > mid) == t.light else 0)
                keep = ImageChops.multiply(cur, t.mask).histogram()[255]
                extra = ImageChops.subtract(cur, t.mask).histogram()[255]
                if keep >= self.keep_ratio * ref_n and extra <= (1.0 - self.keep_ratio) * 1.5 * ref_n:
                    return True
        # OV6b: 윤곽(가장자리) 비교. 예전 문턱 비교만으로는
        #  - 글자 뒤 배경 일부만 밝아지거나 어두워지면(경기장·움직이는 메뉴 배경) '바뀜'으로 잘못 봐서 덮개를 지웠다가(깜빡임)
        #    바로 다른 묶음 자리로 옮겼고(튐),
        #  - 글자색을 못 읽어 흰색/검은색으로 정한 덮개(흐린 글자)는 글자 지도가 비어 늘 '바뀜'이었음(유지·고정이 전혀 안 됨).
        # 재생 시험: 밝기 조각 1,260번 중 '바뀜' 오판 61 → 0, 실제로 바뀐 글자 267번은 전부 '바뀜'(놓침 0).
        # 같은 글자 최저 0.78, 바뀐 글자 최고 0.44 → 문턱 0.7.
        if t.gray is None:
            return False
        if g is None:
            g = frame.crop(t.mbox).convert("L")
        return self._ncc(t.gray, g.filter(ImageFilter.FIND_EDGES)) >= self.same_edge

    def _new(self, m, frame, tick) -> _Track:
        t = _Track()
        t.key = (m.entry.id, m.ko); t.box = tuple(m.box); t.plan = plan_for(frame, m, self.font_path)
        t.miss = 0; t.pend = None; t.pend_n = 0; t.hidden = False; t.born = tick
        t.full = True; t.miss_t = None; t.fmiss = False
        self.next_tid += 1; t.tid = self.next_tid
        self._make_ref(t, frame)
        return t

    def _small(self, a, b) -> bool:
        h = max(a[3], b[3], 1.0)
        tol = max(self.move_frac * h, self.move_px)
        dx = abs((a[0] + a[2] / 2) - (b[0] + b[2] / 2)); dy = abs((a[1] + a[3] / 2) - (b[1] + b[3] / 2))
        return dx <= tol and dy <= max(0.35 * h, self.move_px * 0.5) \
            and abs(a[2] - b[2]) <= self.size_frac * max(a[2], b[2]) and abs(a[3] - b[3]) <= 0.3 * h

    def update(self, frame, matches, font_path: str, full: bool = True, now: float | None = None, ocr: bool = True):
        """이번 갱신의 매칭 → 화면에 그릴 계획(Plan) 목록.
        full: 이번 갱신이 화면 전체 OCR인지(OV6b: 전체 OCR의 줄 묶음을 기준으로 삼음). now: 시각(초, 기록·유지 시간용).
        ocr: 이번 갱신에 새로 OCR했는지. False(고정 판정: 같은 줄 캐시를 다시 매칭)면 '연속 n번' 확인 횟수를 늘리지 않음
             — 같은 OCR 결과를 다시 본 것은 새 증거가 아님(예전에는 다음 tick 재판정만으로 '2번 연속'이 채워져 바로 옮겼음).
        덮개마다 한 일은 self.events에 (tid, key, 동작, 이유, Plan, OCR 박스, 덧붙임)으로 남깁니다(진단 기록용)."""
        self.font_path = font_path
        self.tick = getattr(self, "tick", 0) + 1
        tick = self.tick
        now = float(tick) if now is None else now
        st = {"keep": 0, "move": 0, "new": 0, "hold": 0, "drop": 0, "wait": 0, "block": 0}
        ev = self.events = []
        if not self.enabled:
            self.stats = st
            self.shown = [((m.entry.id, m.ko), tuple(m.box), plan_for(frame, m, font_path)) for m in matches]
            return [p for _, _, p in self.shown]
        uc = {}

        def unchanged(t):
            v = uc.get(id(t))
            if v is None:
                v = uc[id(t)] = self._unchanged(t, frame)
            return v

        def relayout(t, m, why):
            old = t.plan.rect
            t.box = tuple(m.box); t.plan = plan_for(frame, m, font_path); self._make_ref(t, frame)
            t.pend = None; t.pend_n = 0; t.full = full; st["move"] += 1
            r = t.plan.rect
            ev.append((t, "moved", why, m.box, f"d={abs((r[0] + r[2]) - (old[0] + old[2])) / 2:.0f},"
                                               f"{abs((r[1] + r[3]) - (old[1] + old[3])) / 2:.0f}"))

        self.cpend = [c for c in getattr(self, "cpend", []) if c[2] >= tick - 1]
        free = list(self.tracks)
        out = []
        # 짝 맺기(OV6b): 같은 키 후보 중 '가장 가까운 짝'부터 전체에서 맺음. 예전에는 매칭 순서대로 욕심껏 골라서,
        # 같은 문구가 여러 개인 목록(LOCKED ×5 등)에서 박스가 흔들리면 이웃 줄의 덮개를 가져가 버리기도 했음.
        cands = []
        for i, m in enumerate(matches):
            k = (m.entry.id, m.ko)
            for t in free:
                if t.key != k:
                    continue
                h = max(t.box[3], m.box[3], 1.0)
                dx = abs((t.box[0] + t.box[2] / 2) - (m.box[0] + m.box[2] / 2)) / h
                dy = abs((t.box[1] + t.box[3] / 2) - (m.box[1] + m.box[3] / 2)) / h
                iou = _iou(t.box, m.box)
                if iou >= 0.2 or (dx <= 4 and dy <= 1.5):
                    cands.append((-(iou - 0.1 * (dx + dy)), i, id(t), t))
        cands.sort(key=(lambda c: c[:3]) if self.global_pairs else (lambda c: (c[1], c[0], c[2])))
        got: dict[int, _Track] = {}
        used = set()
        for _, i, tid_, t in cands:
            if i in got or tid_ in used:
                continue
            got[i] = t; used.add(tid_)
        free = [t for t in free if id(t) not in used]
        pairs = [(m, got.get(i)) for i, m in enumerate(matches)]
        for m, t in pairs:
            if t is None:
                # OV6b: 조각 OCR이 '전체 OCR로 정한 덮개' 자리에서 다른 문구를 읽었는데 그 자리 영어 픽셀이 그대로면
                # 줄 묶음 차이로 봄 → 새 덮개를 만들지 않고 원래 덮개를 남김(다음 전체 OCR이 판정)
                #       전체 OCR끼리라도 그 자리 영어가 그대로면 confirm_ticks번 연속 같은 새 문구가 나올 때만 바꿈
                #       (한 번만 잘못 읽힌 문구가 잠깐 덮였다가 원래 문구로 돌아오는 깜빡임 방지)
                why_new = "full" if full else "partial"
                if self.contest:
                    mb = (m.box[0], m.box[1], m.box[0] + m.box[2], m.box[1] + m.box[3])
                    # 새 매칭 박스의 절반 이상이 기존 덮개 안에 있을 때만(같은 줄을 다르게 묶음·줄 일부만 읽음).
                    # 작은 조각 덮개 위로 더 큰 문단이 새로 잡힌 것은 새 글일 수 있으므로 막지 않음
                    rival = next((f for f in free if _covered(
                        mb, (f.box[0], f.box[1], f.box[0] + f.box[2], f.box[1] + f.box[3])) > 0.5 and unchanged(f)), None)
                    if rival is not None:
                        k = (m.entry.id, m.ko)
                        prev_n = 0
                        for c in self.cpend:
                            if c[0] == k and c[2] >= tick - 1 and self._small(c[1], m.box):
                                prev_n = c[3]; self.cpend.remove(c); break
                        n = prev_n + (1 if ocr else 0)
                        pblock = ocr and not full and rival.full       # 조각 OCR은 전체 OCR로 정한 덮개를 못 바꿈
                        if pblock or n < self.confirm:
                            if not pblock and n > 0:
                                self.cpend.append((k, tuple(m.box), tick, n))
                            st["block"] += 1
                            ev.append((None, "blocked", "contest-partial" if pblock else f"contest{n}/{self.confirm}",
                                       m.box, f"vs={rival.tid}", k))
                            continue
                        why_new = "contest-confirmed"
                t = self._new(m, frame, tick); t.full = full; st["new"] += 1
                ev.append((t, "new", why_new, m.box, ""))
            elif self._small(t.box, m.box):
                t.pend = None; t.pend_n = 0; st["keep"] += 1
                if full:
                    t.full = True
                ev.append((t, "kept", "small", m.box, ""))
            elif not unchanged(t):
                relayout(t, m, "ink-changed")
            elif self.authority and not full:
                # 원래 자리 영어가 그대로: 조각 OCR의 다른 묶음으로는 옮기지 않음(전체 OCR로 정한 덮개는 그대로,
                # 조각 OCR로 정한 덮개는 다음 전체 OCR 묶음에 한 번 맞춤). 정지 화면에서 옮김 0을 목표로 함
                st["wait"] += 1
                ev.append((t, "wait", "partial-vs-full" if t.full else "partial-wait-full", m.box, ""))
            elif self.authority and full and not t.full:
                # 조각 OCR로 정한 덮개를 전체 OCR 묶음으로 바로 맞춤(한 번만 옮김)
                relayout(t, m, "full-authority")
            else:
                # 원래 자리 영어가 그대로인데 박스만 크게 달라짐 = OCR 묶음 차이. 연속으로 나올 때만 옮김
                if t.pend is not None and self._small(t.pend, m.box):
                    t.pend_n += 1 if ocr else 0
                else:
                    t.pend = tuple(m.box); t.pend_n = 1
                if t.pend_n >= self.confirm:
                    relayout(t, m, "move-confirmed")
                else:
                    st["wait"] += 1
                    ev.append((t, "wait", f"pend{t.pend_n}/{self.confirm}", m.box, ""))
            t.miss = 0; t.miss_t = None; t.fmiss = False
            out.append(t)
        held = []
        for t in free:
            t.miss += 1
            if t.miss_t is None:
                t.miss_t = now
            if full:
                t.fmiss = True
            # 다른 문구가 그 자리에 새로 잡혔으면 바로 지움(글자가 바뀐 것: 묵은 번역 방지). 아무것도 안 잡혔고
            # 원래 자리 영어 픽셀이 그대로일 때만(OCR이 잠깐 못 읽음) hold_ticks번까지 남김.
            # OV6b: 조각 OCR에서만 놓쳤으면(전체 OCR은 아직 안 함) 다음 전체 OCR까지(hold_full_sec 한도) 남김.
            #       예전에는 0.7초 뒤 지웠다가 4초 뒤 전체 OCR에서 다시 나타나 깜빡였음.
            claimed = next((o for o in out if _rect_overlap(t.plan.rect, o.plan.rect) > 0.2), None)
            if claimed is not None:
                st["drop"] += 1; ev.append((t, "dropped", "claimed", None, f"by={claimed.tid}"))
            elif not unchanged(t):
                st["drop"] += 1; ev.append((t, "dropped", "ink-changed", None, f"miss={t.miss}"))
            elif t.miss <= self.hold:
                held.append(t); st["hold"] += 1; ev.append((t, "held", "missed-keep", None, f"miss={t.miss}"))
            elif self.hold_full and not t.fmiss and now - t.miss_t <= self.hold_full_sec:
                held.append(t); st["hold"] += 1; ev.append((t, "held", "wait-full", None, f"miss={t.miss}"))
            else:
                st["drop"] += 1
                ev.append((t, "dropped", "hold-expired" + ("-full" if t.fmiss else "-time"), None, f"miss={t.miss}"))
        for t in out:
            t.hidden = False
        self.tracks = out + held
        self.stats = st
        self.shown = [(t.key, t.box, t.plan) for t in self.tracks if not t.hidden]     # 시험·진단용
        return [p for _, _, p in self.shown]


def wait_for_game(timeout: float, settle: float) -> bool:
    print(f"[대기] 매든이 켜지기를 기다립니다 (최대 {int(timeout)}초)...", flush=True)
    t0 = time.time()
    while not game_running():
        if time.time() - t0 > timeout:
            print("[대기] 매든이 켜지지 않아 오버레이를 끝냅니다.", flush=True)
            return False
        time.sleep(2)
    print(f"[대기] 매든 실행 확인. 부팅 화면이 지나도록 {int(settle)}초 뒤 시작합니다.", flush=True)
    time.sleep(settle)
    return True


class App:
    HK = {"toggle": 1, "scan": 2, "mode": 3, "force_unknown": 4, "quit": 5}

    def __init__(self, args):
        self.args = args
        self.cfg = load_config(args.config)
        self.mode = (args.mode or self.cfg.get("mode", "B")).upper()
        self.active = True
        self.matcher = Matcher(self.cfg["dict"], self.cfg)      # 시작할 때 사전을 다시 읽음
        # unknown_crops가 비어 있으면(배포 기본) 모르는 줄의 화면 조각 그림은 저장하지 않음(계정 이름이 찍힐 수 있음)
        self.store = UnknownStore(self.cfg["unknown"], self.cfg.get("unknown_crops") or "")
        self.ocr = Ocr(self.cfg.get("ocr_lang", ["en-US", "en", "*"]), self.cfg.get("ocr_width", 2560), self.cfg.get("ocr_secondary", ["ko"]))
        if not is_english(self.ocr.lang):
            print(english_missing_message(self.ocr.lang), flush=True)
        cap = self.cfg.get("capture", {})
        self.source_img = Image.open(args.source).convert("RGB") if args.source else None
        self.cap = None if self.source_img else make_capture(cap.get("backend", "dxgi"), cap.get("monitor", 0))
        self.screen = (0, 0) + ((self.source_img.size) if self.source_img else
                                (self.cap.rect[2] - self.cap.rect[0], self.cap.rect[3] - self.cap.rect[1]))
        self.origin = (0, 0) if self.source_img else (self.cap.rect[0], self.cap.rect[1])
        W, H = self.screen[2], self.screen[3]
        self.factor = min(1.0, self.cfg.get("ocr_width", 2560) / W)
        self.lines = []          # 모드 B: 화면 전체의 OCR 줄 캐시(게임 창 영역 좌표)
        self.prev_small = None
        o = self.cfg.get("overlay", {})
        self.tracker = LabelTracker(o.get("stable", {}))
        tc = o.get("trace", {})
        tpath = tc.get("path", os.path.join("work", "overlay_trace.tsv"))
        # 진단 기록(OV6b): 실제 화면을 읽을 때만(--source 시험 이미지는 기록 안 함)
        # 상대 경로는 설정 파일 폴더(배포판: exe 폴더) 기준. 폴더가 없으면 첫 기록 때 만듦(TraceLog._open)
        self.trace = TraceLog(tpath if os.path.isabs(tpath) else os.path.join(self.cfg.get("_base", HERE), tpath),
                              tc.get("max_mb", 16), tc.get("keep", 2), tc.get("enabled", False) and not args.source)
        self.trace_tick = 0
        self.require_game = bool(self.cfg.get("require_game_foreground", True)) and self.source_img is None
        self.gamewin = GameWindow(self.cfg.get("game_exes", GAME_EXES))
        self.region = None       # 지금 읽는 영역(캡처 화면 좌표 x0, y0, x1, y1) = 매든 창과 화면의 겹친 곳
        self.paused = None       # 매든 창이 맨 앞이 아니라 쉬는 중이면 그 이유
        self.last_sig = None     # 마지막으로 화면에 올린 덮개 묶음(같으면 다시 안 그림)
        self.last_full = 0.0     # 모드 B: 마지막 전체 다시 읽기 시각(time.monotonic)
        self.panel_until = 0.0
        self.timer = 0
        print(f"[시작] 한글 오버레이 {VERSION} / 모드 {self.mode} / OCR {self.ocr.label} / 화면 {W}x{H} / 사전 {len(self.matcher.entries)}개 "
              f"{self.matcher.counts()} / 캡처 {'이미지 ' + args.source if self.source_img else type(self.cap).__name__}",
              flush=True)

    # --- 공통
    def grab(self) -> Image.Image:
        if self.source_img is not None:
            return self.source_img
        img = None
        for _ in range(10):
            img = self.cap.grab(150)
            if img is not None:
                break
        return img

    def game_region(self):
        """읽을 영역(캡처 화면 좌표). 매든 창이 맨 앞이 아니면 None(OV5: 다른 창의 글을 읽지 않음)."""
        W, H = self.screen[2], self.screen[3]
        if not self.require_game:
            return (0, 0, W, H)
        r = self.gamewin.foreground_rect()
        if r is None:
            return None
        ox, oy = self.origin
        x0, y0 = max(0, r[0] - ox), max(0, r[1] - oy)
        x1, y1 = min(W, r[2] - ox), min(H, r[3] - oy)
        if x1 - x0 < 64 or y1 - y0 < 64:
            return None          # 매든 창이 이 모니터에 없음(overlay_config.json capture.monitor 확인)
        return (x0, y0, x1, y1)

    def _pause(self, why: str):
        """매든 창이 맨 앞이 아니면: 덮개를 숨기고 캡처·OCR·unknown 기록을 멈춤."""
        if self.paused != why:
            print(f"[쉼] {why}", flush=True)
            self.trace.row(time.monotonic(), self.trace_tick, "PAUSE", reason="fg-lost",
                           extra=f"shown={len(getattr(self.tracker, 'shown', []) or [])}")
            self.trace.flush(force=True)
        self.paused = why
        if getattr(self, "overlay", None) is not None and self.overlay.visible:
            self.overlay.hide()
        self.lines = []; self.prev_small = None; self.last_full = 0.0
        self.tracker.reset(); self.last_sig = None; self.region = None
        self.store._present = set()

    def grab_region(self):
        """(영역 그림, 영역) 또는 (None, None). 매든 창 밖(다른 창·작업 표시줄)은 잘라 냄."""
        reg = self.game_region()
        if reg is None:
            self._pause("매든 창이 맨 앞이 아니라 번역을 멈춤(매든 창을 누르면 다시 시작)")
            return None, None
        if self.paused:
            print("[다시 시작] 매든 창이 맨 앞", flush=True)
            self.trace.row(time.monotonic(), self.trace_tick, "RESUME", reason="fg-back")
            self.paused = None
        img = self.grab()
        if img is None:
            return None, None
        if reg != (0, 0, img.width, img.height):
            img = img.crop(reg)
        return img, reg

    def _reload(self):
        if self.matcher.reload_if_changed():
            print(f"[사전] 바뀐 사전을 다시 읽음: {len(self.matcher.entries)}개", flush=True)

    # --- 모드 A
    def scan_once(self, force=False):
        self._reload()
        t = time.perf_counter()
        img, reg = self.grab_region()
        if img is None:
            return None, None
        lines = self.ocr.recognize(img, factor=self.factor)
        res = self.matcher.match(lines, img.width, img.height, force=force)
        new = self.store.add(res.unknowns, img, source="live-" + self.mode + ("-force" if force else ""))
        self.store.save()
        ms = int((time.perf_counter() - t) * 1000)
        print(f"[스캔] 줄 {len(lines)} / 매칭 {len(res.matches)} / 모르는 줄 {len(res.unknowns)}(새 {new}) / {ms}ms", flush=True)
        for m in res.matches:
            print(f"   {m.entry.id} {m.text!r} → {m.ko}", flush=True)
        return img, res

    def show_panel(self, res):
        p = self.cfg.get("panel", {})
        img = render_panel(res.matches, len(res.unknowns), self.cfg)
        W = self.screen[2]
        mg = p.get("margin", 40)
        x = W - img.width - mg if "right" in p.get("anchor", "top-right") else mg
        y = mg if "top" in p.get("anchor", "top-right") else self.screen[3] - img.height - mg
        self.panel.show_image(img, self.origin[0] + x, self.origin[1] + y)
        self.panel_until = time.time() + p.get("seconds", 10)
        return img

    # --- 모드 B
    def tick_overlay(self):
        self._reload()
        img, reg = self.grab_region()
        if img is None:
            return None
        if reg != self.region:          # 매든 창이 움직이거나 크기가 바뀌면 처음부터
            self.lines = []; self.prev_small = None; self.last_full = 0.0; self.tracker.reset(); self.last_sig = None
            self.region = reg
            self.trace.row(time.monotonic(), self.trace_tick, "RESET", reason="region", rect=(reg[0], reg[1], reg[2] - reg[0], reg[3] - reg[1]))
        o = self.cfg.get("overlay", {})
        t0 = time.perf_counter()
        W, H = img.size
        full_rect = (0, 0, W, H)
        rects, small, ratio = changed_regions(self.prev_small, img, o.get("tile", 128), o.get("diff_threshold", 24),
                                              o.get("min_changed_tiles", 1), o.get("diff_scale", 4),
                                              o.get("min_changed_px", 3), o.get("full_screen_ratio", 0.6))
        now = time.monotonic()
        why = "전체" if rects == [full_rect] else "부분"
        every = o.get("full_rescan_sec", 4) or 0
        if every > 0 and rects != [full_rect] and now - self.last_full >= every:
            rects = [full_rect]; why = "주기 전체"       # 놓친 변화가 있어도 몇 초 안에 저절로 바로잡힘
        if not rects and not self.tracker.busy():
            return None     # 기준 그림(prev_small)은 그대로: 천천히 바뀌는 글자(서서히 나타남)도 쌓이면 잡힘
        if not rects:
            why = "고정 판정"     # 남겨 둔 덮개가 있으면 OCR 없이 매칭·고정 판정만 다시(오래 남지 않게)
        if rects and rects != [full_rect]:
            rects = expand_rects(rects, self.lines, W, H)
            if sum((r[2] - r[0]) * (r[3] - r[1]) for r in rects) > o.get("full_screen_ratio", 0.6) * W * H:
                rects = [full_rect]; why = "넓어서 전체"
        if rects == [full_rect]:
            self.last_full = now
            self.prev_small = small
        else:
            # 기준 그림은 '마지막으로 OCR한 때의 모습': 다시 읽은 사각형만 새 그림으로 바꿈
            s = max(1, int(o.get("diff_scale", 4)))
            for r in rects:
                b = (r[0] // s, r[1] // s, -(-r[2] // s), -(-r[3] // s))
                self.prev_small.paste(small.crop(b), b[:2])
        t = time.perf_counter()
        for r in rects:
            # 사각형과 조금이라도 겹치는 캐시 줄은 모두 버리고 새로 읽음(가운데만 보던 예전 방식은 걸친 줄이 남았음)
            self.lines = [ln for ln in self.lines if not _hits(ln.box, r)]
            crop = img.crop(r)
            self.lines += self.ocr.recognize(crop, offset=(r[0], r[1]), factor=self.factor)
        ocr_ms = (time.perf_counter() - t) * 1000
        res = self.matcher.match(self.lines, img.width, img.height)
        new = self.store.add(res.unknowns, img, source="live-B", continuous=True)
        if new:
            self.store.save()
        shown = [m for m in res.matches if (m.ko or "").strip()]     # 그릴 한글이 없는 매칭은 빈 상자를 그리지 않음
        plans = self.tracker.update(img, shown, self.cfg.get("font", "C:/Windows/Fonts/malgunbd.ttf"),
                                    full=(rects == [full_rect]), now=now, ocr=bool(rects))
        sig = tuple(id(p) for p in plans)
        layer = None
        if sig != self.last_sig:        # 덮개가 그대로면 창을 다시 그리지 않음(깜빡임·CPU 절약)
            layer = render_plans(img.size, plans)
            self.overlay.show_image(layer, self.origin[0] + reg[0], self.origin[1] + reg[1])
            self.last_sig = sig
        self.last_plans = plans
        area = sum((r[2] - r[0]) * (r[3] - r[1]) for r in rects) / (W * H)
        if self.trace.enabled:
            self._trace_refresh(now, why, rects, area, ocr_ms, layer is not None, t0)
        ts = self.tracker.stats
        print(f"[B] {why} {len(rects)}곳(화면 {area:.0%}, 바뀐 타일 {ratio:.0%}) / 줄 {len(self.lines)} / 덮음 {len(plans)}"
              f"(고정 {ts.get('keep', 0)} 이동 {ts.get('move', 0)} 새 {ts.get('new', 0)} 유지 {ts.get('hold', 0)} 대기 {ts.get('wait', 0)}) / "
              f"새 모르는 줄 {new} / OCR {int(ocr_ms)}ms / 전체 {int((time.perf_counter() - t0) * 1000)}ms", flush=True)
        return layer

    TRACE_WHY = {"전체": "full", "부분": "partial", "주기 전체": "periodic", "넓어서 전체": "wide", "고정 판정": "recheck"}

    def _trace_refresh(self, now, why, rects, area, ocr_ms, redrawn, t0):
        """진단 기록: 갱신 한 줄(REFRESH) + 덮개마다 한 줄(LABEL). 글 내용은 쓰지 않고 키(id#해시)만 씀."""
        tr = self.trace
        self.trace_tick += 1
        tk = self.trace_tick
        rf = self.TRACE_WHY.get(why, why)
        rs = ";".join(f"{r[0]},{r[1]},{r[2] - r[0]},{r[3] - r[1]}" for r in rects[:6])
        tr.row(now, tk, "REFRESH", rf, reason=("redraw" if redrawn else "same"),
               extra=f"n={len(self.tracker.shown)} rects={len(rects)} area={area:.2f} ocr={int(ocr_ms)} "
                     f"tot={int((time.perf_counter() - t0) * 1000)} lines={len(self.lines)} r={rs}")
        for e in self.tracker.events:
            t, act, why_, ocr, extra = e[:5]
            if t is None:      # blocked: 그리지 않은 새 매칭
                tr.row(now, tk, "LABEL", rf, "", TraceLog.key(e[5]), act, why_, ocr=ocr, extra=extra)
                continue
            p = t.plan
            tr.row(now, tk, "LABEL", rf, t.tid, TraceLog.key(t.key), act, why_, rect=p.xywh, size=p.size,
                   nl=len(p.lines), ocr=ocr, extra=extra)
        tr.flush()

    def set_mode(self, mode):
        self.mode = mode
        self.panel.hide(); self.overlay.hide()
        if self.timer:
            user32.KillTimer(None, self.timer); self.timer = 0
        self.lines = []; self.prev_small = None; self.last_full = 0.0
        self.tracker.reset(); self.last_sig = None; self.region = None
        self.trace.row(time.monotonic(), self.trace_tick, "MODE", reason=f"{mode}-{'on' if self.active else 'off'}")
        if mode == "B" and self.active:
            hz = max(1, min(4, self.cfg.get("overlay", {}).get("hz", 3)))
            self.timer = user32.SetTimer(None, 0, int(1000 / hz), None)
        print(f"[모드] {mode}", flush=True)

    # --- 실행
    def run_once(self):
        """--once: 창 없이 한 번 처리하고 결과 그림 저장."""
        os.makedirs(os.path.join(HERE, "out"), exist_ok=True)
        if self.mode == "A":
            img, res = self.scan_once()
            panel = render_panel(res.matches, len(res.unknowns), self.cfg)
            canvas = img.convert("RGBA")
            p = self.cfg.get("panel", {}); mg = p.get("margin", 40)
            canvas.alpha_composite(panel, (canvas.width - panel.width - mg, mg))
            out = os.path.join(HERE, "out", "live_A.png")
        else:
            layer = self.tick_overlay_nowin()
            canvas = self.grab().convert("RGBA"); canvas.alpha_composite(layer)
            out = os.path.join(HERE, "out", "live_B.png")
        from offline_render import mask_privacy   # 저장 그림에는 계정 ID 영역을 모자이크
        mask_privacy(canvas, self.cfg.get("privacy_zones", [])).resize((canvas.width // 2, canvas.height // 2)).save(out)
        print(f"[저장] {out}", flush=True)

    def tick_overlay_nowin(self):
        img = self.grab()
        lines = self.ocr.recognize(img, factor=self.factor)
        res = self.matcher.match(lines, img.width, img.height)
        shown = [m for m in res.matches if (m.ko or "").strip()]
        print(f"[B] 줄 {len(lines)} / 덮음 {len(shown)}", flush=True)
        return render_overlay_layer(img, shown, self.cfg.get("font", "C:/Windows/Fonts/malgunbd.ttf"))

    def run(self):
        _register_class()
        self.panel = LayeredWindow("MaddenKo Panel")
        self.overlay = LayeredWindow("MaddenKo Overlay")
        print(f"[창] 캡처 제외 설정: 패널 0x{self.panel.affinity():X}, 오버레이 0x{self.overlay.affinity():X} "
              f"(0x11이면 WDA_EXCLUDEFROMCAPTURE)", flush=True)
        hk = self.cfg.get("hotkeys", {})
        for name, hid in self.HK.items():
            mods, vk = parse_hotkey(hk.get(name, ""))
            if vk and not user32.RegisterHotKey(None, hid, mods, vk):
                print(f"[경고] 단축키 {name}({hk.get(name)}) 등록 실패: 다른 프로그램이 쓰는 중일 수 있습니다", flush=True)
        print("[단축키] " + ", ".join(f"{k}={v}" for k, v in hk.items()), flush=True)
        self.trace.row(time.monotonic(), 0, "START", reason="OV6b",
                       extra=f"hz={self.cfg.get('overlay', {}).get('hz', 3)} full_rescan={self.cfg.get('overlay', {}).get('full_rescan_sec', 4)} "
                             f"hold={self.tracker.hold} confirm={self.tracker.confirm} authority={int(self.tracker.authority)} "
                             f"contest={int(self.tracker.contest)} hold_full={int(self.tracker.hold_full)} screen={self.screen[2]}x{self.screen[3]}")
        self.set_mode(self.mode)
        housekeeping = user32.SetTimer(None, 0, 250, None)
        deadline = time.time() + self.args.duration if self.args.duration else None
        self.next_game_check = time.time() + 3
        if self.args.scan_on_start and self.mode == "A":
            _, res = self.scan_once()
            if res is not None:
                self.show_panel(res)
            if res is not None and self.args.save_panel:
                render_panel(res.matches, len(res.unknowns), self.cfg).save(os.path.join(HERE, "out", "live_panel.png"))
        msg = w.MSG()
        try:
            while user32.GetMessageW(byref(msg), None, 0, 0) > 0:
                if msg.message == WM_HOTKEY:
                    self.on_hotkey(msg.wParam)
                elif msg.message == WM_TIMER:
                    if msg.wParam == self.timer and self.mode == "B" and self.active:
                        try:
                            self.tick_overlay()
                        except Exception as e:  # 한 번 실패해도 계속
                            print(f"[오류] {e}", flush=True)
                    elif msg.wParam == housekeeping:
                        self.trace.flush()
                        if self.panel.visible and (time.time() > self.panel_until
                                                   or (self.require_game and self.gamewin.foreground_rect() is None)):
                            self.panel.hide()        # 시간이 지났거나 매든 창이 맨 앞이 아니면 패널 닫기
                        if deadline and time.time() > deadline:
                            user32.PostQuitMessage(0)
                        if self.args.wait_game and time.time() > self.next_game_check:
                            self.next_game_check = time.time() + 3
                            if not game_running():
                                print("[끝] 매든이 꺼져서 오버레이도 끕니다.", flush=True)
                                user32.PostQuitMessage(0)
                user32.TranslateMessage(byref(msg)); user32.DispatchMessageW(byref(msg))
        finally:
            for hid in self.HK.values():
                user32.UnregisterHotKey(None, hid)
            self.store.save()
            self.trace.row(time.monotonic(), self.trace_tick, "END")
            self.trace.close()
            if self.cap:
                self.cap.close()
            print("[끝]", flush=True)

    def on_hotkey(self, hid):
        if hid == self.HK["quit"]:
            user32.PostQuitMessage(0)
        elif hid == self.HK["toggle"]:
            self.active = not self.active
            print(f"[켜기/끄기] {'켬' if self.active else '끔'}", flush=True)
            if not self.active:
                self.panel.hide(); self.overlay.hide()
            self.set_mode(self.mode)
        elif not self.active:
            return
        elif hid == self.HK["mode"]:
            self.set_mode("B" if self.mode == "A" else "A")
        elif hid == self.HK["scan"] and self.mode == "A":
            if self.panel.visible:
                self.panel.hide()
            else:
                _, res = self.scan_once()
                if res is not None:
                    self.show_panel(res)
        elif hid == self.HK["force_unknown"]:
            _, res = self.scan_once(force=True)
            if res is not None:
                print(f"[강제 기록] 모르는 줄 {len(res.unknowns)}개를 unknown.tsv에 반영", flush=True)


def main():
    ap = argparse.ArgumentParser(description="매든 서버 문구 화면 번역(실시간 뼈대)")
    ap.add_argument("--config", default=os.path.join(HERE, "overlay_config.json"))
    ap.add_argument("--mode", choices=["A", "B", "a", "b"])
    ap.add_argument("--source", help="화면 대신 쓸 이미지 파일(시험용)")
    ap.add_argument("--once", action="store_true", help="한 번 처리하고 out/live_<모드>.png 저장 후 종료")
    ap.add_argument("--scan-on-start", action="store_true")
    ap.add_argument("--save-panel", action="store_true", help="--scan-on-start 때 패널 그림을 out/live_panel.png로 저장")
    ap.add_argument("--duration", type=float, default=0)
    ap.add_argument("--wait-game", action="store_true", help="매든이 켜질 때까지 기다렸다 시작하고, 매든이 꺼지면 같이 끝남")
    ap.add_argument("--wait-timeout", type=float, default=600, help="--wait-game: 매든을 기다리는 최대 초")
    ap.add_argument("--wait-settle", type=float, default=30, help="--wait-game: 매든 실행 확인 뒤 시작까지 기다리는 초")
    ap.add_argument("--version", action="version", version=f"한글 오버레이 {VERSION}")
    args = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    if FROZEN:
        kernel32.SetConsoleTitleW(f"매든 한글 오버레이 {VERSION} - 이 창을 닫으면 오버레이도 꺼집니다")
        print(f"매든 한글 오버레이 {VERSION} (비공식 팬 패치)\n"
              "  끝내기: Ctrl+Alt+Q 또는 이 창 닫기 / 켜기·끄기: Ctrl+Alt+K\n"
              "  매든 창이 맨 앞에 있을 때만 동작합니다. 그 전에는 '[쉼]'이라고 나오며 기다립니다.", flush=True)
    try:
        if args.wait_game and not args.source and not wait_for_game(args.wait_timeout, args.wait_settle):
            return
        app = App(args)
        if args.once:
            app.run_once()
        else:
            app.run()
    except OcrUnavailable as e:
        print(f"\n[오류] {e}", flush=True)
        _hold_window()
        sys.exit(2)
    except FileNotFoundError as e:
        print(f"\n[오류] 파일을 찾지 못했습니다: {e.filename}", flush=True)
        if str(e.filename or "").lower().endswith((".json", ".tsv")):
            print("  overlay_config.json과 server_dict.tsv가 MaddenKR_Overlay.exe와 같은 폴더에 있어야 합니다.", flush=True)
        _hold_window()
        sys.exit(2)
    except Exception as e:
        import traceback
        traceback.print_exc()
        print(f"\n[오류] 오버레이가 예기치 않게 멈췄습니다: {e}\n"
              "  이 창의 내용을 GitHub 이슈(버그 제보)에 붙여 주시면 고치는 데 도움이 됩니다.", flush=True)
        _hold_window()
        sys.exit(1)


def _hold_window():
    """exe로 실행했을 때 오류 창이 바로 닫히지 않게 Enter를 기다림(콘솔이 없거나 입력이 막혀 있으면 그냥 넘어감)."""
    if not FROZEN:
        return
    try:
        input("Enter 키를 누르면 창을 닫습니다...")
    except (EOFError, OSError, RuntimeError):
        pass


if __name__ == "__main__":
    main()
