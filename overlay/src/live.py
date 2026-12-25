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
- 사전에 없는 영어 줄은 unknown.tsv에 자동으로 쌓입니다.
- 1223(2026-12-23): unknown 저장은 묶어서(unknown_save_sec), 파일이 잠겨 있어도 번역은 계속, 줄 수 상한(unknown_max_rows),
  시작·다시 시작·캡처 재연결 직후(unknown_quiet_sec)는 기록 안 함. 이름 제외 unknown_exclude_names / unknown_exclude_account(matcher.py).
- 옮겨 읽기(2026-12-23, SecondRead, 설정 overlay.second_read): 화면이 멈추면 원본을 1픽셀 옮겨 한 번 더 읽어 첫 읽기가 놓친 문구를 더함.
  그림이 그대로면 주기 전체 다시 읽기는 건너뜀(overlay.full_skip_max_sec마다 한 번은 읽음).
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
- R1(2026-12-18) 녹화용 모드·로그·DWM 재시작 복구
  * 녹화용 모드(설정 record_mode, 기본 false / 트레이 메뉴 / Ctrl+Alt+R): 오버레이·패널 창의 캡처 제외(WDA)를 풀어
    OBS '디스플레이 캡처'에 한글 상자가 찍히게 하고, 오버레이 자신은 모니터 대신 Windows Graphics Capture로
    매든 창(HWND) 하나만 캡처합니다(wgc_capture.py). 창 캡처에는 위에 겹친 오버레이 창이 들어오지 않으므로
    자기 상자를 다시 읽지 않습니다. 창을 숨겼다 보이는 방식이 아니라 깜빡임이 없습니다.
    끄면 예전과 똑같이(WDA 제외 + DXGI 모니터 캡처) 동작합니다.
  * 출력·오류(traceback)를 work\\overlay.log에 남김(크기 제한·회전, 설정 log).
  * DWM 재시작(dwm.exe 프로세스 번호 바뀜)·창 잃음·캡처 설정 풀림을 2초마다 점검해 창을 다시 만들거나 설정·그림을
    다시 올리고, 캡처를 다시 연결합니다. tick 오류가 연속 3번이면 같은 복구를 합니다.

- OV14-A(2026-12-18) 덮개 결정(LabelTracker.update, 설정 overlay.stable에 넣으면 바뀜, 없으면 아래 기본값)
  * O8 화면 전환: 떠 있는 덮개(scene_min=3개 이상) 중 scene_frac=0.6 이상의 자리 영어가 '확실히' 바뀌면(윤곽 상관
    < strong_change_ncc=0.45이고 글자 지도도 다름, 또는 명암 폭이 처음의 fade_ratio=0.5 밑) 모두 지우고 줄 캐시를 비워
    다음 갱신에 전체를 다시 읽음(_after_track). 조각 갱신이었으면 그 갱신의 매칭(캐시 섞임)은 그리지 않음.
  * O1 잔상: 조각 갱신에서 다시 읽지 않은 자리(캐시 줄)로만 이어진 덮개의 영어가 확실히 바뀌면 바로 지우고 그 자리
    캐시 줄을 버려 다시 읽게 함(이름표가 다른 이름으로 바뀜). 못 잡힌 옛 덮개는 같은 한글 덮개가 근처(글자 높이
    dup_near=6배)에 새로 놓이거나 옮겨 오면 지움(중복). 글자가 흐려지며 사라지면 남기지 않음(PRESS TO SKIP ↔ 한글).
  * O3 움직이는 화면: 갱신 사이 바뀐 타일 비율(1/8 회색조)이 두 번 연속 motion_ratio=0.6 이상일 때
    - motion_mode="relaxed"(기본, 2차 조정: 지연 우선): 처음 읽힌 매칭이 확실하고(점수 ≥ motion_exempt_score=0.95)
      '자리 튐'(같은 한글이 확인 창 안에 다른 자리에 있었거나 지금 다른 자리에 못 잡힌 덮개로 있음)이 아니면 바로 그림.
      흐릿한 매칭·자리 튐만 같은 자리 2번 연속(motion_confirm=2) 읽혀야 그림.
    - motion_mode="strict": 새 덮개는 늘 2번 확인(잔상은 더 적지만 경기 중 지연 +OCR 한 번).
    - 확인 창 = max(motion_window_sec=1.5, 2.5 × 갱신 간격)(게임 부하로 갱신이 느려져도 확인이 끊기지 않게). 화면 전환 직후 2번 갱신은 예외.
    이때 '그대로' 판정 윤곽 문턱은 same_edge_motion=0.55(배경 움직임으로 덮개를 지우는 오판 완화).
  * 시험: work\\test_ov14_tracker.py(합성 화면 18개), 재생 비교 work\\replay\\replay_video.py(사용법 work\\replay\\README.md).

- OV16(2026-12-19, v0.2 첫 실사용 녹화 분석 반영)
  * A2 빠른 확인(_fast_tick → LabelTracker.fast_check): OCR 작업 스레드가 도는 동안 새 화면을 잡아(fast_check_sec 간격)
    덮개 자리 영어가 확실히 바뀐 것만 봄. 장면 전환이면 모두, 아니면 글자가 사라진 덮개만 바로 지움(OCR 한 번 몫 덜 늦음).
    지운 덮개는 gone에 남겨, 지우기 전에 찍은 화면의 OCR 결과(늦게 도착)로 다시 그리지 않음(_gone_block, 깜빡임 방지).
  * A3 같은 문구가 덮개보다 넓게 읽히면(원문 낱말이 삐져나옴) 바로 넓힘(_grown, 넓어지는 쪽만). 띠·판 끝은 render.band_limit.
  * 트레이 아이콘: exe 아이콘(배포판) 또는 MaddenKR.ico.
  * 시험: work\\test_ov16_fast.py, work\\test_ov16_layout.py, work\\test_ov16_angle.py(OCR 기울기, ocr_core).

단축키(overlay_config.json의 hotkeys에서 바꿀 수 있음)
  Ctrl+Alt+T  모드 A: 지금 화면 번역(패널 띄우기/닫기)
  Ctrl+Alt+Y  모드 전환(기본 B → A, 다시 누르면 B)
  Ctrl+Alt+K  켜기/끄기
  Ctrl+Alt+U  지금 화면의 모르는 줄 강제 기록(거르기 완화)
  Ctrl+Alt+R  녹화용 모드 켜기/끄기(R1)
  Ctrl+Alt+Q  끝내기
작업 표시줄 알림 영역(트레이) 아이콘을 오른쪽 클릭해도 녹화용 모드·켜기/끄기·끝내기를 고를 수 있습니다.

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
import json
import os
import sys
import threading
import time
import traceback
from ctypes import POINTER, WINFUNCTYPE, byref, c_int, c_void_p, sizeof
from ctypes import wintypes as w

VERSION = "0.2.2"
FROZEN = bool(getattr(sys, "frozen", False))
HERE = os.path.dirname(os.path.abspath(sys.executable if FROZEN else __file__))     # 프로그램 폴더(설정 기본값·사전, 읽기 전용으로 취급)


def _data_dir() -> str:
    """기록·설정을 쓰는 폴더. 환경 변수 MADDENKR_OVERLAY_DATA > exe로 실행 중이면 %LOCALAPPDATA%\\MaddenKR\\overlay > 개발판(HERE)."""
    p = os.environ.get("MADDENKR_OVERLAY_DATA")
    if not p and FROZEN:
        p = os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "MaddenKR", "overlay")
    p = os.path.abspath(p) if p else HERE
    if p != HERE:
        try:
            os.makedirs(p, exist_ok=True)
        except OSError:
            pass
    return p


DATA = _data_dir()
USER_CONFIG = os.path.join(DATA, "overlay_config.user.json")      # 있으면 기본 설정 위에 덮어씀(사용자·설치기용)
sys.path.insert(0, HERE)


def _dpath(p: str) -> str:
    """쓰는 파일 경로: 절대 경로면 그대로, 상대 경로면 데이터 폴더 기준."""
    p = os.path.expandvars(p)
    return p if os.path.isabs(p) else os.path.join(DATA, p)


def _deep_merge(a: dict, b: dict) -> dict:
    for k, v in b.items():
        if isinstance(v, dict) and isinstance(a.get(k), dict):
            _deep_merge(a[k], v)
        else:
            a[k] = v
    return a


def load_app_config(path: str) -> dict:
    """기본 설정(프로그램 폴더) + 사용자 설정(DATA\\overlay_config.user.json, 있을 때만 · 깨졌으면 무시) 합치기."""
    cfg = load_config(path, DATA)
    if os.path.isfile(USER_CONFIG):
        try:
            with open(USER_CONFIG, encoding="utf-8-sig") as f:
                user = json.load(f)
            if isinstance(user, dict):
                _deep_merge(cfg, user)
                for k in ("unknown", "unknown_crops"):            # 사용자 설정의 상대 경로도 데이터 폴더 기준
                    if cfg.get(k) and not os.path.isabs(cfg[k]):
                        cfg[k] = os.path.join(DATA, cfg[k])
        except Exception as e:
            print(f"[설정] {USER_CONFIG}를 읽지 못해 무시합니다: {e}", flush=True)
    return cfg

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
from matcher import Matcher, UnknownStore, is_hangul_w, load_config  # noqa: E402
from ocr_core import Ocr, OcrUnavailable, check_ocr, english_missing_message, is_english  # noqa: E402
from render import font, plan_for, render_overlay_layer, render_plans  # noqa: E402

# ---------------------------------------------------------------- Win32 상수·구조체
WS_POPUP = 0x80000000
WS_EX_LAYERED, WS_EX_TRANSPARENT, WS_EX_TOPMOST = 0x80000, 0x20, 0x8
WS_EX_TOOLWINDOW, WS_EX_NOACTIVATE = 0x80, 0x08000000
WDA_NONE, WDA_EXCLUDEFROMCAPTURE = 0x0, 0x11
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
user32.IsWindow.argtypes = [w.HWND]
user32.DestroyWindow.argtypes = [w.HWND]
user32.ShowWindow.argtypes = [w.HWND, c_int]
user32.PostMessageW.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM]
user32.SetForegroundWindow.argtypes = [w.HWND]
user32.TrackPopupMenu.argtypes = [w.HMENU, w.UINT, c_int, c_int, c_int, w.HWND, c_void_p]
user32.CreatePopupMenu.restype = w.HMENU
user32.AppendMenuW.argtypes = [w.HMENU, w.UINT, ctypes.c_size_t, w.LPCWSTR]
user32.DestroyMenu.argtypes = [w.HMENU]
user32.LoadIconW.argtypes = [w.HINSTANCE, c_void_p]
user32.LoadIconW.restype = w.HICON
user32.RegisterWindowMessageW.argtypes = [w.LPCWSTR]
user32.RegisterWindowMessageW.restype = w.UINT


# ---------------------------------------------------------------- 로그 파일(R1 2026-12-18)
class _RotatingLog:
    """줄마다 시각을 붙여 파일에 씀. max_bytes를 넘으면 overlay.log → .1 → .2 … (keep개까지)로 돌림. 스레드 안전."""

    def __init__(self, path: str, max_bytes: int, keep: int):
        self.path = path; self.max_bytes = max(64 * 1024, int(max_bytes)); self.keep = max(1, int(keep))
        self.lock = threading.Lock()
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        self.f = None; self.size = 0
        self._open()

    def _open(self):
        self.size = os.path.getsize(self.path) if os.path.exists(self.path) else 0
        if self.size >= self.max_bytes:
            self._rotate()
        self.f = open(self.path, "a", encoding="utf-8", newline="\n")

    def _rotate(self):
        if self.f:
            self.f.close(); self.f = None
        for i in range(self.keep, 0, -1):
            src = self.path if i == 1 else f"{self.path}.{i - 1}"
            try:
                if os.path.exists(src):
                    os.replace(src, f"{self.path}.{i}")
            except OSError:
                pass
        self.size = 0

    def write_lines(self, tag: str, lines):
        with self.lock:
            try:
                ts = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
                data = "".join(f"{ts} {tag}{ln}\n" for ln in lines)
                if self.size + len(data) > self.max_bytes:
                    self._rotate(); self._open()
                self.f.write(data); self.f.flush(); self.size += len(data)
            except Exception:       # 기록 실패는 번역을 멈추지 않음
                pass


class _LogTee:
    """sys.stdout / sys.stderr 대신: 원래 콘솔(있으면)과 로그 파일에 같이 씀. pythonw(콘솔 없음)에서도 파일에는 남음."""

    def __init__(self, orig, log: _RotatingLog, tag: str):
        self.orig = orig; self.log = log; self.tag = tag; self.buf = ""
        self.encoding = "utf-8"; self.errors = "replace"

    def write(self, s):
        if not isinstance(s, str):
            s = str(s)
        if self.orig is not None:
            try:
                self.orig.write(s)
            except Exception:
                pass
        self.buf += s
        if "\n" in self.buf:
            *done, self.buf = self.buf.split("\n")
            self.log.write_lines(self.tag, done)
        return len(s)

    def flush(self):
        if self.orig is not None:
            try:
                self.orig.flush()
            except Exception:
                pass

    def isatty(self):
        return False

    def reconfigure(self, **kw):
        if self.orig is not None and hasattr(self.orig, "reconfigure"):
            try:
                self.orig.reconfigure(**kw)
            except Exception:
                pass


def setup_logging(cfg: dict) -> str | None:
    """설정 log {enabled(기본 true), path(기본 work/overlay.log), max_mb(기본 5), keep(기본 3)}.
    처리 안 된 예외(traceback)는 표준 오류로 가므로 같은 파일에 남음.
    (faulthandler는 쓰지 않음: Windows에서는 ctypes가 처리하는 접근 위반까지 '치명 오류'로 적어 기록이 오해를 부름.
     파이썬 자체가 죽는 경우는 Windows 이벤트 로그(응용 프로그램 오류)에 남음)"""
    lc = cfg.get("log", {}) if isinstance(cfg, dict) else {}
    if not lc.get("enabled", True):
        return None
    path = _dpath(lc.get("path", os.path.join("work", "overlay.log")))
    try:
        log = _RotatingLog(path, float(lc.get("max_mb", 5)) * 1024 * 1024, lc.get("keep", 3))
    except OSError as e:
        print(f"[로그] 로그 파일을 열지 못함: {e}", flush=True)
        return None
    for name in ("stdout", "stderr"):
        orig = getattr(sys, name)
        if orig is not None and hasattr(orig, "reconfigure"):
            try:
                orig.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass
        setattr(sys, name, _LogTee(orig, log, "" if name == "stdout" else "[stderr] "))
    return path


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
    """투명·클릭 통과·최상위·포커스 안 가져감·캡처 제외 창. 내용은 RGBA 그림으로 통째로 바꿉니다.

    R1(2026-12-18): exclude=False(녹화용 모드)면 캡처 제외를 풀어 OBS 등 화면 캡처에 보이게 합니다.
    recover(): 창이 없어졌으면 다시 만들고, 캡처 설정과 마지막 그림을 다시 올립니다(DWM 재시작 뒤)."""

    def __init__(self, title: str, exclude: bool = True):
        self.title = title
        self.exclude = exclude
        self.hwnd = None
        self.visible = False
        self.broken = False         # 마지막 그리기(UpdateLayeredWindow)가 실패함 → 점검 때 복구
        self._last = None           # (그림, x, y): 복구 때 다시 올림
        self._create()

    def _create(self):
        ex = WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE
        self.hwnd = user32.CreateWindowExW(ex, _CLASS, self.title, WS_POPUP, 0, 0, 1, 1, None, None,
                                           kernel32.GetModuleHandleW(None), None)
        if not self.hwnd:
            raise OSError(f"창 만들기 실패: {ctypes.get_last_error()}")
        self.visible = False
        self.apply_affinity()

    @property
    def want_affinity(self) -> int:
        return WDA_EXCLUDEFROMCAPTURE if self.exclude else WDA_NONE

    def apply_affinity(self) -> bool:
        ok = user32.SetWindowDisplayAffinity(self.hwnd, self.want_affinity)
        self.aff_ok = bool(ok)
        self.excluded = bool(ok) and self.exclude
        if not ok:
            print(f"[경고] SetWindowDisplayAffinity(0x{self.want_affinity:X}) 실패(오류 {ctypes.get_last_error()}). "
                  f"Windows 10 2004 이상이 필요합니다.", flush=True)
        return bool(ok)

    def set_exclude(self, on: bool) -> bool:
        self.exclude = bool(on)
        return self.apply_affinity()

    def alive(self) -> bool:
        return bool(self.hwnd) and bool(user32.IsWindow(self.hwnd))

    def recover(self) -> bool:
        """창이 없으면 다시 만들고(True 반환), 있으면 캡처 설정만 다시 겁니다. 보이던 그림은 다시 올립니다."""
        recreated = False
        was_visible = self.visible
        if not self.alive():
            self.hwnd = None
            self._create()
            recreated = True
        else:
            self.apply_affinity()
        self.broken = False
        if self._last is not None and was_visible:       # 숨겨 둔 창(쉼·패널 닫힘)은 다시 보이지 않음
            img, x, y = self._last
            self.show_image(img, x, y)
        return recreated

    def destroy(self):
        if self.alive():
            user32.DestroyWindow(self.hwnd)
        self.hwnd = None; self.visible = False

    def affinity(self) -> int:
        v = w.DWORD()
        user32.GetWindowDisplayAffinity(self.hwnd, byref(v))
        return v.value

    def show_image(self, img: Image.Image, x: int, y: int):
        """RGBA 그림을 (x, y)에 그립니다(픽셀 단위 알파)."""
        self._last = (img, x, y)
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
        ok = user32.UpdateLayeredWindow(self.hwnd, sdc, byref(w.POINT(x, y)), byref(w.SIZE(W, H)), mdc,
                                        byref(w.POINT(0, 0)), 0, byref(blend), ULW_ALPHA)
        gdi32.SelectObject(mdc, old); gdi32.DeleteObject(bmp); gdi32.DeleteDC(mdc); user32.ReleaseDC(None, sdc)
        if not ok:
            self.broken = True
        user32.ShowWindow(self.hwnd, SW_SHOWNOACTIVATE)
        self.visible = True

    def hide(self):
        user32.ShowWindow(self.hwnd, SW_HIDE)
        self.visible = False


# ---------------------------------------------------------------- 트레이 아이콘(R1 2026-12-18)
class NOTIFYICONDATAW(ctypes.Structure):
    _fields_ = [("cbSize", w.DWORD), ("hWnd", w.HWND), ("uID", w.UINT), ("uFlags", w.UINT),
                ("uCallbackMessage", w.UINT), ("hIcon", w.HICON), ("szTip", w.WCHAR * 128), ("dwState", w.DWORD),
                ("dwStateMask", w.DWORD), ("szInfo", w.WCHAR * 256), ("uVersion", w.UINT),
                ("szInfoTitle", w.WCHAR * 64), ("dwInfoFlags", w.DWORD), ("guidItem", ctypes.c_byte * 16),
                ("hBalloonIcon", w.HICON)]


_shell32 = ctypes.WinDLL("shell32", use_last_error=True)
_shell32.Shell_NotifyIconW.argtypes = [w.DWORD, POINTER(NOTIFYICONDATAW)]
WM_APP_TRAY = 0x8000 + 1
NIM_ADD, NIM_MODIFY, NIM_DELETE = 0, 1, 2
NIF_MESSAGE, NIF_ICON, NIF_TIP = 1, 2, 4
MF_STRING, MF_CHECKED, MF_SEPARATOR = 0x0, 0x8, 0x800
TPM_RIGHTBUTTON, TPM_NONOTIFY, TPM_RETURNCMD = 0x2, 0x80, 0x100
WM_LBUTTONUP, WM_RBUTTONUP, WM_CONTEXTMENU, WM_NULL = 0x0202, 0x0205, 0x007B, 0x0000


_shell32.ExtractIconExW.argtypes = [w.LPCWSTR, c_int, POINTER(w.HICON), POINTER(w.HICON), w.UINT]
_shell32.ExtractIconExW.restype = w.UINT
user32.LoadImageW.argtypes = [w.HINSTANCE, w.LPCWSTR, w.UINT, c_int, c_int, w.UINT]
user32.LoadImageW.restype = w.HANDLE


def _tray_icon_handle():
    """트레이 아이콘(OV16): exe로 실행하면 exe에 들어 있는 프로그램 아이콘(작은 크기), 아니면 이 폴더의
    MaddenKR.ico, 둘 다 없으면 Windows 기본 프로그램 아이콘."""
    try:
        if getattr(sys, "frozen", False):
            small = w.HICON()
            n = _shell32.ExtractIconExW(sys.executable, 0, None, byref(small), 1)
            if n and small:
                print("[트레이] 아이콘: 프로그램(exe) 아이콘", flush=True)
                return small
        p = os.path.join(HERE, "MaddenKR.ico")
        if os.path.exists(p):
            cx, cy = user32.GetSystemMetrics(49), user32.GetSystemMetrics(50)     # SM_CXSMICON, SM_CYSMICON
            h = user32.LoadImageW(None, p, 1, cx, cy, 0x10)                       # IMAGE_ICON, LR_LOADFROMFILE
            if h:
                print("[트레이] 아이콘: MaddenKR.ico", flush=True)
                return h
    except Exception:
        traceback.print_exc()
    return user32.LoadIconW(None, c_void_p(32512))   # IDI_APPLICATION


class TrayIcon:
    """알림 영역 아이콘. 오른쪽(또는 왼쪽) 클릭 → 메뉴: 녹화용 모드 / 번역 켜기·끄기 / 끝내기.
    items(): [(명령 번호, 글, 체크 여부) 또는 None(구분선)], on_command(번호)."""
    CLASS = "MaddenKoTray"

    def __init__(self, tip: str, items, on_command):
        self.items = items; self.on_command = on_command; self.tip = tip
        self.msg_taskbar = user32.RegisterWindowMessageW("TaskbarCreated")

        @WNDPROC
        def proc(hwnd, msg, wp, lp):
            try:
                if msg == WM_APP_TRAY and (lp & 0xFFFF) in (WM_RBUTTONUP, WM_LBUTTONUP, WM_CONTEXTMENU):
                    self._menu()
                    return 0
                if msg == self.msg_taskbar and self.msg_taskbar:      # 탐색기 다시 시작 → 아이콘 다시 붙임
                    self._notify(NIM_ADD)
                    return 0
            except Exception:
                traceback.print_exc()
            return user32.DefWindowProcW(hwnd, msg, wp, lp)
        self._proc = proc           # 콜백이 사라지지 않게 붙잡아 둠
        wc = WNDCLASSW()
        wc.lpfnWndProc = proc
        wc.hInstance = kernel32.GetModuleHandleW(None)
        wc.lpszClassName = self.CLASS
        user32.RegisterClassW(byref(wc))
        self.hwnd = user32.CreateWindowExW(WS_EX_TOOLWINDOW, self.CLASS, "MaddenKo Tray", WS_POPUP, 0, 0, 0, 0,
                                           None, None, kernel32.GetModuleHandleW(None), None)
        if not self.hwnd:
            raise OSError(f"트레이 창 만들기 실패: {ctypes.get_last_error()}")
        self.icon = _tray_icon_handle()
        self.added = self._notify(NIM_ADD)

    def _nid(self) -> NOTIFYICONDATAW:
        nid = NOTIFYICONDATAW()
        nid.cbSize = sizeof(NOTIFYICONDATAW); nid.hWnd = self.hwnd; nid.uID = 1
        nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP; nid.uCallbackMessage = WM_APP_TRAY; nid.hIcon = self.icon
        nid.szTip = self.tip[:127]
        return nid

    def _notify(self, op) -> bool:
        return bool(_shell32.Shell_NotifyIconW(op, byref(self._nid())))

    def set_tip(self, tip: str):
        self.tip = tip
        if self.added:
            self._notify(NIM_MODIFY)

    def _menu(self):
        m = user32.CreatePopupMenu()
        try:
            for it in self.items():
                if it is None:
                    user32.AppendMenuW(m, MF_SEPARATOR, 0, None)
                else:
                    cid, text, checked = it
                    user32.AppendMenuW(m, MF_STRING | (MF_CHECKED if checked else 0), cid, text)
            pt = w.POINT()
            user32.GetCursorPos(byref(pt))
            user32.SetForegroundWindow(self.hwnd)       # 이것이 있어야 메뉴 밖을 누르면 메뉴가 닫힘
            cmd = user32.TrackPopupMenu(m, TPM_RIGHTBUTTON | TPM_NONOTIFY | TPM_RETURNCMD, pt.x, pt.y, 0, self.hwnd, None)
            user32.PostMessageW(self.hwnd, WM_NULL, 0, 0)
        finally:
            user32.DestroyMenu(m)
        if cmd:
            self.on_command(int(cmd))

    def close(self):
        if self.added:
            self._notify(NIM_DELETE); self.added = False
        if self.hwnd:
            user32.DestroyWindow(self.hwnd); self.hwnd = None


# ---------------------------------------------------------------- 패널(모드 A) 그리기
def render_panel(matches, unknown_n: int, cfg: dict, status: str = "") -> Image.Image:
    p = cfg.get("panel", {})
    width = p.get("width", 1150); fpx = p.get("font_px", 34); alpha = p.get("alpha", 215)
    max_rows = p.get("max_rows", 24)
    f_en = font(cfg.get("font_regular", "%WINDIR%/Fonts/malgun.ttf"), int(fpx * 0.72))
    f_ko = font(cfg.get("font", "%WINDIR%/Fonts/malgunbd.ttf"), fpx)
    f_head = font(cfg.get("font", "%WINDIR%/Fonts/malgunbd.ttf"), int(fpx * 0.8))
    rows, seen = [], set()
    for m in sorted(matches, key=lambda m: (m.box[1], m.box[0])):
        k = _mkey(m)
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
        self.hwnd = None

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
        self.hwnd = hwnd            # R1: 녹화용 모드는 이 창(HWND) 하나만 캡처
        return (pt.x, pt.y, pt.x + rc.right, pt.y + rc.bottom)


# ---------------------------------------------------------------- 덮개 고정(모드 B, OV5)
def _mkey(m) -> tuple:
    """덮개 동일성 키(OV14C O2): matcher가 준 (대표 사전 id, 한글). 한글이 같은 사전 변종을 같은 덮개로 봄."""
    return getattr(m, "group_key", None) or (m.entry.id, m.ko)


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
                 "tid", "full", "miss_t", "fmiss", "gray", "std", "prov")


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
        # OV14(2026-12-18) O1·O3·O8
        self.strong_ncc = c.get("strong_change_ncc", 0.45)   # 윤곽 상관이 이보다 낮고 글자 지도도 다르면 '확실히 바뀜'
        self.fade_ratio = c.get("fade_ratio", 0.5)           # 덮개 자리 명암 폭이 처음의 이 비율 밑이면 글자가 사라지는 중(0=끔)
        self.dup_near = c.get("dup_near", 6.0)               # O1: 새로 놓인 같은 한글 덮개 근처(글자 높이 배수)의 못 잡힌 옛 덮개는 지움(0=끔)
        self.scene_frac = c.get("scene_frac", 0.6)           # O8: 떠 있는 덮개 중 이 비율 이상이 확실히 바뀌면 화면 전환
        self.scene_min = c.get("scene_min", 3)
        self.motion_ratio = c.get("motion_ratio", 0.6)       # O3: 갱신 사이 바뀐 타일 비율이 두 번 연속 이 이상이면 '움직이는 화면'(경기 중 카메라는 대개 0.6~1, 움직이는 메뉴 배경은 0.5 밑)
        self.motion_confirm = c.get("motion_confirm", 2)     # O3: 움직이는 화면에서 새 덮개는 같은 자리에서 이만큼 연속 읽혀야(1=끔)
        self.motion_window = c.get("motion_window_sec", 1.5)
        self.same_edge_motion = c.get("same_edge_motion", 0.55)   # O3: 움직이는 화면에서 '그대로' 판정 윤곽 문턱(배경 움직임 오판 완화)
        self.cache_block = c.get("block_cache_new", True)    # O1: 조각 갱신에서 캐시 줄만으로는 새 덮개를 만들지 않음
        # OV16 A2: OCR 사이 빠른 확인(App._fast_tick → fast_check). OCR이 도는 동안(0.3~0.5초) 새 화면으로 덮개 자리 영어가
        # 확실히 바뀌었는지(_strong)만 보고, 장면 전환이면 모두·글자가 사라진 덮개는 그것만 바로 지움. 지운 덮개는 gone에 남겨
        # 그보다 먼저 찍은 화면의 OCR 결과(작업 스레드에서 늦게 도착)로 다시 그리지 않게 막음(깜빡임 방지).
        self.grow_fix = c.get("grow_fix", True)      # OV16 A3: 같은 문구가 더 넓게 읽히면 바로 넓힘(_grown)
        self.fast_on = c.get("fast_check", True)
        self.fast_sec = c.get("fast_check_sec", 0.12)
        self.gone = []           # OV16: (한글, 박스, 지운 시각)
        self.npend = []          # O3: 확인 기다리는 새 매칭 (한글, 박스, 시각, 횟수)
        # O3 완화(2026-12-18 2차): 'relaxed'(기본) = 움직이는 화면에서도 처음 읽힌 매칭이 확실하고(점수 ≥ motion_exempt_score)
        # 최근(확인 창 안)에 같은 한글이 다른 자리에 있다가 사라진 '자리 튐'이 아니면 바로 그림. 'strict' = 늘 2번 확인.
        # 확인 창은 갱신 간격에 맞춰 늘림(창 = max(motion_window_sec, 2.5 × 갱신 간격)): 게임 부하로 OCR이 느려져도 확인이 끊기지 않게.
        self.motion_mode = c.get("motion_mode", "relaxed")
        self.motion_exempt_score = c.get("motion_exempt_score", 0.95)
        self.motion_prov = c.get("motion_provisional", False)  # 켜면: 바로 그린 덮개가 다음 OCR에서 다시 안 읽히면 붙잡아 두지 않음(재생 시험: 묵은 덮개 −7%, 깜빡임 +9% → 기본 끔)
        self.recent = []         # O3: 최근 사라진 덮개 (한글, 박스, 시각)
        self.last_now = None
        self.prev_sm = None      # O3: 지난 갱신 프레임의 작은 회색조
        self.prev_r = 0.0
        self.after_scene = 0
        self.scene_cut = False   # O8: 이번 갱신에서 화면 전환으로 모두 지움 → 갱신 루프가 줄 캐시를 비우고 전체 다시 읽음
        self.stale_boxes = []    # O1: 조각 갱신에서 캐시 줄로만 이어진 덮개 중 글자가 확실히 바뀐 것 → 갱신 루프가 그 자리 캐시 줄을 버림
        self.motion = False
        self._edge_th = self.same_edge
        self.tracks: list[_Track] = []
        self.stats = {}
        self.events = []
        self.next_tid = 0

    def reset(self):
        self.tracks = []; self.cpend = []
        self.npend = []; self.prev_sm = None; self.prev_r = 0.0
        self.recent = []; self.last_now = None
        self.gone = []

    def fast_check(self, frame, now: float) -> bool:
        """OV16 A2: OCR 사이 빠른 확인. 새 화면(frame)에서 덮개 자리 영어가 확실히 바뀐(_strong) 덮개를 지움.
        - 장면 전환(O8과 같은 기준: 떠 있는 덮개 scene_min개 이상 중 scene_frac 이상이 확실히 바뀜): 자리 글자가 그대로인
          덮개만 남기고 모두 지움 + scene_cut(갱신 루프가 줄 캐시를 비우고 전체 다시 읽음).
        - 아니면 확실히 바뀐 덮개만 지움(움직이는 화면에서는 글자가 흐려지며 사라진 것만: 배경 움직임 오판 방지)
          + stale_boxes(그 자리 캐시 줄을 버리고 다음 갱신에 다시 읽음).
        바뀐 것이 있으면 True(다시 그려야 함). OCR·매칭은 하지 않음."""
        self.scene_cut = False; self.stale_boxes = []
        self.events = []
        if not self.enabled or not self.tracks:
            return False
        self._ink_cache = {}
        strong = [t for t in self.tracks if self._strong(t, frame)]
        if not strong:
            return False
        n = len(self.tracks)
        why = "fast-gone"
        if n >= max(1, self.scene_min) and len(strong) >= max(self.scene_frac * n, self.scene_min):
            drop = [t for t in self.tracks if t in strong or not self._unchanged(t, frame)]
            self.scene_cut = True; self.after_scene = 2; self.cpend = []; self.npend = []
            self.motion = False
            why = "fast-scene"
        elif self.motion:
            drop = [t for t in strong if (self._ink_state(t, frame)[2] or 9.0) < self.fade_ratio]
        else:
            drop = strong
        if not drop:
            return False
        ids = {id(t) for t in drop}
        for t in drop:
            st_ = self._ink_state(t, frame)
            self.events.append((t, "dropped", why, None, f"ncc={-1 if st_[1] is None else st_[1]:.2f} "
                                                     f"sr={-1 if st_[2] is None else st_[2]:.2f}"))
        self.gone = [g for g in self.gone if now - g[2] <= 3.0] + [(t.key[1], tuple(t.box), now) for t in drop]
        if not self.scene_cut:
            self.stale_boxes = [tuple(t.box) for t in drop]
        self.recent = [r for r in self.recent] + [(t.key[1], tuple(t.box), now) for t in drop]
        self.tracks = [t for t in self.tracks if id(t) not in ids]
        self.stats = {"keep": len(self.tracks), "move": 0, "new": 0, "hold": 0, "drop": len(drop), "wait": 0, "block": 0}
        self.shown = [(t.key, t.box, t.plan) for t in self.tracks if not t.hidden]
        return True

    def _gone_block(self, m, now: float) -> bool:
        """OV16: 빠른 확인으로 지운 덮개 자리의 같은 한글을, 지우기 전에 찍은 화면(늦게 도착한 OCR 결과)으로 다시 그리지 않음."""
        if not self.gone:
            return False
        h = max(m.box[3], 1.0)
        cx, cy = m.box[0] + m.box[2] / 2, m.box[1] + m.box[3] / 2
        for ko, b, tg in self.gone:
            if ko == m.ko and now <= tg + 0.02 and abs(b[0] + b[2] / 2 - cx) <= max(2.0 * h, 16) \
                    and abs(b[1] + b[3] / 2 - cy) <= max(1.2 * h, 12):
                return True
        return False

    def busy(self) -> bool:
        """남겨 둔(이번에 안 잡힌) 덮개나 옮길지 기다리는 덮개가 있음 → 화면이 그대로여도 다음 갱신에 다시 판정해야 함."""
        # 다음 전체 OCR을 기다리며 남겨 둔 덮개(wait-full)는 다시 판정해도 결과가 같으므로 빼고 셈(전체 OCR은 주기대로 옴)
        # 옮길지 기다리는 덮개(pend)도 빼고 셈: 다시 판정해도 새 OCR이 없으면 확인 횟수가 늘지 않음(OV6b)
        return any(0 < t.miss <= self.hold for t in self.tracks)

    def settled(self) -> bool:
        """전체 읽기를 한 번 더 해도 달라질 것이 없음: 못 잡힌·옮길지 기다리는·조각 읽기로만 정한 덮개가 없음."""
        return not getattr(self, "cpend", None) and all(t.full and t.miss == 0 and t.pend is None for t in self.tracks)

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
        t.mask = None; t.gray = None; t.std = None
        x, y, w_, h = t.box
        t.mbox = (max(0, int(x)), max(0, int(y)), min(frame.width, int(x + w_ + 1)), min(frame.height, int(y + h + 1)))
        if t.mbox[2] - t.mbox[0] >= 4 and t.mbox[3] - t.mbox[1] >= 4:
            g0 = frame.crop(t.mbox).convert("L")
            t.std = ImageStat.Stat(g0).stddev[0]       # OV14: 글자가 흐려지며 사라지는지 보는 기준(명암 폭)
            if self.same_edge > 0:
                t.gray = g0.filter(ImageFilter.FIND_EDGES)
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

    def _ink_state(self, t: _Track, frame):
        """(글자 지도 그대로?, 윤곽 상관 또는 None, 명암 폭 비율 또는 None). 한 갱신 안에서는 캐시해서 씀."""
        c = getattr(self, "_ink_cache", None)
        if c is not None and id(t) in c:
            return c[id(t)]
        g = None; ok = False
        if t.mask is not None:
            ref_n = t.mask.histogram()[255]
            if ref_n >= 15:
                g = frame.crop(t.mbox).convert("L")
                mid = t.mid + (ImageStat.Stat(g).mean[0] - t.mean)     # 영역 전체가 밝아지거나 어두워진 만큼 문턱도 옮김(배경 연출)
                cur = g.point(lambda v: 255 if (v > mid) == t.light else 0)
                keep = ImageChops.multiply(cur, t.mask).histogram()[255]
                extra = ImageChops.subtract(cur, t.mask).histogram()[255]
                ok = keep >= self.keep_ratio * ref_n and extra <= (1.0 - self.keep_ratio) * 1.5 * ref_n
        sr = None
        if getattr(t, "std", None) and t.std > 8 and self.fade_ratio > 0:
            if g is None:
                g = frame.crop(t.mbox).convert("L")
            sr = ImageStat.Stat(g).stddev[0] / t.std
        ncc = None
        if not ok and t.gray is not None:
            if g is None:
                g = frame.crop(t.mbox).convert("L")
            ncc = self._ncc(t.gray, g.filter(ImageFilter.FIND_EDGES))
        res = (ok, ncc, sr)
        if c is not None:
            c[id(t)] = res
        return res

    def _strong(self, t: _Track, frame) -> bool:
        """OV14: 덮개 자리 영어가 '확실히' 바뀌었거나 사라짐(흐려짐 포함). 화면 전환(O8)·캐시 잔상(O1) 판정용.
        보통 판정(_unchanged, 윤곽 0.7)보다 훨씬 엄격(윤곽 0.45 미만 + 글자 지도 다름, 또는 명암 폭이 절반 밑)."""
        ok, ncc, sr = self._ink_state(t, frame)
        if sr is not None and sr < self.fade_ratio:
            return True
        if ok or (sr is not None and sr > 1.5):     # 명암 폭이 커짐 = 흐리게 나타나던 글자가 또렷해지는 중(사라짐 아님)
            return False
        return ncc is not None and ncc < self.strong_ncc

    def _unchanged(self, t: _Track, frame) -> bool:
        """처음 잡을 때의 영어 글자가 지금도 그 자리에 그대로 있는지.
        OV14: 명암 폭이 처음의 fade_ratio 밑으로 줄면(글자가 흐려지며 사라짐: 컷신 PRESS TO SKIP ↔ 한글 번갈아 나옴) '바뀜'.
        움직이는 화면(O3)에서는 윤곽 문턱을 same_edge_motion으로 낮춤(배경 움직임으로 '바뀜' 오판 줄임)."""
        ok, ncc, sr = self._ink_state(t, frame)
        if sr is not None and sr < self.fade_ratio:
            return False
        if ok:
            return True
        if ncc is None:
            return False
        return ncc >= self._edge_th

    # OV6b: 윤곽(가장자리) 비교를 둔 이유. 예전 문턱 비교만으로는
    #  - 글자 뒤 배경 일부만 밝아지거나 어두워지면(경기장·움직이는 메뉴 배경) '바뀜'으로 잘못 봐서 덮개를 지웠다가(깜빡임)
    #    바로 다른 묶음 자리로 옮겼고(튐),
    #  - 글자색을 못 읽어 흰색/검은색으로 정한 덮개(흐린 글자)는 글자 지도가 비어 늘 '바뀜'이었음(유지·고정이 전혀 안 됨).
    # 재생 시험: 밝기 조각 1,260번 중 '바뀜' 오판 61 → 0, 실제로 바뀐 글자 267번은 전부 '바뀜'(놓침 0).
    # 같은 글자 최저 0.78, 바뀐 글자 최고 0.44 → 문턱 0.7(same_edge_ncc). OV14의 '확실히 바뀜'은 0.45(strong_change_ncc).

    def _new(self, m, frame, tick) -> _Track:
        t = _Track()
        t.key = _mkey(m); t.box = tuple(m.box); t.plan = plan_for(frame, m, self.font_path)
        t.miss = 0; t.pend = None; t.pend_n = 0; t.hidden = False; t.born = tick
        t.full = True; t.miss_t = None; t.fmiss = False; t.prov = False
        self.next_tid += 1; t.tid = self.next_tid
        self._make_ref(t, frame)
        return t

    def _small(self, a, b) -> bool:
        h = max(a[3], b[3], 1.0)
        tol = max(self.move_frac * h, self.move_px)
        dx = abs((a[0] + a[2] / 2) - (b[0] + b[2] / 2)); dy = abs((a[1] + a[3] / 2) - (b[1] + b[3] / 2))
        return dx <= tol and dy <= max(0.35 * h, self.move_px * 0.5) \
            and abs(a[2] - b[2]) <= self.size_frac * max(a[2], b[2]) and abs(a[3] - b[3]) <= 0.3 * h

    @staticmethod
    def _grown(a, b) -> bool:
        """OV16 A3: 새 박스 b가 덮개 박스 a를 (거의) 감싸면서 왼쪽이나 오른쪽으로 글자 높이 0.5배 넘게 더 넓음."""
        h = max(a[3], 1.0)
        if not (0.7 <= b[3] / h <= 1.6):
            return False
        ov = min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1])
        if ov < 0.6 * min(a[3], b[3]):
            return False
        tol = 0.25 * h
        if b[0] > a[0] + tol or b[0] + b[2] < a[0] + a[2] - tol:
            return False
        return (a[0] - b[0]) > 0.5 * h or (b[0] + b[2]) - (a[0] + a[2]) > 0.5 * h

    def _motion_ratio(self, frame) -> float:
        """O3: 지난 갱신 프레임과 비교한 바뀐 타일 비율(1/8 회색조, 타일 16px=화면 128px, 픽셀 차이 > 20이 3개 이상)."""
        sm = frame.convert("L").reduce(8)
        prev, self.prev_sm = self.prev_sm, sm
        if prev is None or prev.size != sm.size:
            return 0.0
        d = ImageChops.difference(prev, sm).point(lambda v: 255 if v > 20 else 0).reduce(16)
        h = d.histogram()
        return sum(h[int(255 * 3 / 256) + 1:]) / max(1, d.width * d.height)

    def update(self, frame, matches, font_path: str, full: bool = True, now: float | None = None, ocr: bool = True,
               rects=None):
        """이번 갱신의 매칭 → 화면에 그릴 계획(Plan) 목록.
        full: 이번 갱신이 화면 전체 OCR인지(OV6b: 전체 OCR의 줄 묶음을 기준으로 삼음). now: 시각(초, 기록·유지 시간용).
        ocr: 이번 갱신에 새로 OCR했는지. False(고정 판정: 같은 줄 캐시를 다시 매칭)면 '연속 n번' 확인 횟수를 늘리지 않음
             — 같은 OCR 결과를 다시 본 것은 새 증거가 아님(예전에는 다음 tick 재판정만으로 '2번 연속'이 채워져 바로 옮겼음).
        rects: 이번에 다시 읽은 사각형(x0, y0, x1, y1) 목록(OV14, 없으면 모름). 그 밖의 매칭은 줄 캐시에서 온 것.
        OV14(2026-12-18)
          O8 화면 전환: 떠 있는 덮개(scene_min개 이상) 중 scene_frac 이상의 자리 영어가 '확실히' 바뀌면(_strong) 모두 지우고
             scene_cut=True(갱신 루프가 줄 캐시를 비우고 다음에 전체를 다시 읽음). 조각 갱신이면 이번 매칭(캐시 섞임)은 그리지 않음.
          O1 잔상: 조각 갱신에서 다시 읽지 않은 자리(캐시 줄)로만 이어진 덮개의 영어가 확실히 바뀌면 지우고 stale_boxes에 남김.
             못 잡힌 옛 덮개는 같은 한글 덮개가 근처(글자 높이 dup_near배)에 새로 놓이거나 옮겨 오면 남기지 않고 지움.
             글자가 흐려지며 사라지면(명암 폭 < fade_ratio) '그대로'로 보지 않아 남기지 않음.
          O3 움직이는 화면: 갱신 사이 바뀐 타일 비율이 두 번 연속 motion_ratio 이상이면 새 덮개는 같은 자리에서
             motion_confirm번 연속 읽힐 때만 그림(화면 전환 직후 2번은 예외: 새 화면은 바로 덮음). '그대로' 윤곽 문턱도 낮춤.
        덮개마다 한 일은 self.events에 (tid, key, 동작, 이유, Plan, OCR 박스, 덧붙임)으로 남깁니다(진단 기록용)."""
        self.font_path = font_path
        self.tick = getattr(self, "tick", 0) + 1
        tick = self.tick
        now = float(tick) if now is None else now
        st = {"keep": 0, "move": 0, "new": 0, "hold": 0, "drop": 0, "wait": 0, "block": 0}
        ev = self.events = []
        if not self.enabled:
            self.stats = st
            self.shown = [(_mkey(m), tuple(m.box), plan_for(frame, m, font_path)) for m in matches]
            return [p for _, _, p in self.shown]
        uc = {}
        self._ink_cache = {}
        self.scene_cut = False; self.stale_boxes = []
        old_tracks = list(self.tracks)
        win = self.motion_window
        if self.last_now is not None and now > self.last_now:
            win = max(win, 2.5 * (now - self.last_now))     # O3: 갱신이 느리면 확인 창도 늘림
        # O3: 움직이는 화면인지(두 번 연속 크게 바뀜). 화면 전환 직후는 예외
        r_now = self._motion_ratio(frame) if ocr else self.prev_r
        if ocr:
            self.motion = (self.motion_confirm > 1 and r_now >= self.motion_ratio and self.prev_r >= self.motion_ratio
                           and self.after_scene <= 0)
            self.prev_r = r_now
            if self.after_scene > 0:
                self.after_scene -= 1
        self._edge_th = min(self.same_edge, self.same_edge_motion) if self.motion else self.same_edge
        motion = self.motion and ocr
        # O8: 화면 전환 — 떠 있는 덮개 대부분의 자리 글자가 확실히 바뀜 → 모두 지움
        if len(self.tracks) >= max(1, self.scene_min):
            strong = [t for t in self.tracks if self._strong(t, frame)]
            if len(strong) >= max(self.scene_frac * len(self.tracks), self.scene_min):
                # 자리 글자가 그대로인 덮개(글자 지도 또는 윤곽이 같음)는 남김: 팝업 몇 개만 닫혀도 전체가 지워져 깜빡이던 것 방지
                self.motion = False; motion = False; self._edge_th = self.same_edge
                kept = []
                for t in self.tracks:
                    if t not in strong and self._unchanged(t, frame):
                        kept.append(t); continue
                    stt_ = self._ink_state(t, frame)
                    st["drop"] += 1; ev.append((t, "dropped", "scene", None, f"strong={len(strong)}/{len(self.tracks)} "
                                               f"ncc={-1 if stt_[1] is None else stt_[1]:.2f} sr={-1 if stt_[2] is None else stt_[2]:.2f}"))
                self.tracks = kept; self.cpend = []; self.npend = []
                self.scene_cut = True; self.after_scene = 2
                if not full:
                    for t in kept:
                        st["keep"] += 1; ev.append((t, "kept", "scene-same", None, ""))
                    self.stats = st
                    self.shown = [(t.key, t.box, t.plan) for t in kept]
                    return [p for _, _, p in self.shown]
        rx = [tuple(r) for r in rects] if (rects and not full) else None

        def from_cache(box):
            """조각 갱신에서 이 매칭 박스가 다시 읽은 사각형과 전혀 겹치지 않음(=줄 캐시로만 이어짐)."""
            if rx is None:
                return False
            x, y, w_, h_ = box
            return not any(x < r[2] and x + w_ > r[0] and y < r[3] and y + h_ > r[1] for r in rx)
        fresh = set()        # O1: 이번에 새로 놓이거나 옮긴 덮개

        def unchanged(t):
            v = uc.get(id(t))
            if v is None:
                v = uc[id(t)] = self._unchanged(t, frame)
            return v

        def relayout(t, m, why):
            old = t.plan.rect
            t.box = tuple(m.box); t.plan = plan_for(frame, m, font_path); self._make_ref(t, frame)
            self._ink_cache.pop(id(t), None); uc.pop(id(t), None); fresh.add(id(t))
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
            k = _mkey(m)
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
                        k = _mkey(m)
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
                if self.cache_block and why_new == "partial" and from_cache(m.box):
                    # O1: 이번에 다시 읽지 않은 자리의 캐시 줄만으로는 새 덮개를 만들지 않음(지금 화면에 없는 글을 덮던 잔상)
                    st["block"] += 1
                    ev.append((None, "blocked", "cache-only", m.box, "", (m.entry.id, m.ko)))
                    continue
                if self._gone_block(m, now):
                    # OV16: 빠른 확인으로 이미 지운 덮개 — 이 OCR은 지우기 전에 찍은 화면이라 다시 그리지 않음
                    st["block"] += 1
                    ev.append((None, "blocked", "fast-gone", m.box, "", (m.entry.id, m.ko)))
                    continue
                if motion and why_new in ("full", "partial"):
                    # O3: 움직이는 화면 — 같은 자리(같은 한글)에서 연속으로 읽힐 때만 새 덮개
                    h = max(m.box[3], 1.0)
                    mcx, mcy = m.box[0] + m.box[2] / 2, m.box[1] + m.box[3] / 2
                    jump = any(r[0] == m.ko and now - r[2] <= win and
                               (abs(r[1][0] + r[1][2] / 2 - mcx) > max(2.0 * h, 16) or abs(r[1][1] + r[1][3] / 2 - mcy) > max(1.2 * h, 12))
                               for r in self.recent) or any(f.key[1] == m.ko for f in free)   # 같은 한글 덮개가 다른 자리에 있음
                    if self.motion_mode != "strict" and not jump and getattr(m, "score", 1.0) >= self.motion_exempt_score:
                        why_new = "motion-ok"
                        t = self._new(m, frame, tick); t.full = full; st["new"] += 1; fresh.add(id(t))
                        ev.append((t, "new", why_new, m.box, ""))
                        t.miss = 0; t.miss_t = None; t.fmiss = False
                        t.prov = self.motion_prov        # 다음 OCR에서 다시 안 읽히면 남기지 않음(움직이는 화면의 한 번짜리 오독)
                        out.append(t)
                        continue
                    prev = next((c for c in self.npend if c[0] == m.ko and now - c[2] <= win
                                 and abs((c[1][0] + c[1][2] / 2) - (m.box[0] + m.box[2] / 2)) <= max(2.0 * h, 16)
                                 and abs((c[1][1] + c[1][3] / 2) - (m.box[1] + m.box[3] / 2)) <= max(1.2 * h, 12)), None)
                    n = (prev[3] if prev else 0) + 1
                    if prev:
                        self.npend.remove(prev)
                    if n < self.motion_confirm:
                        self.npend.append((m.ko, tuple(m.box), now, n))
                        st["block"] += 1
                        ev.append((None, "blocked", f"motion{n}/{self.motion_confirm}", m.box, "", _mkey(m)))
                        continue
                    why_new = "motion-confirmed"
                t = self._new(m, frame, tick); t.full = full; st["new"] += 1; fresh.add(id(t))
                ev.append((t, "new", why_new, m.box, ""))
            elif from_cache(m.box) and self._strong(t, frame):
                # O1: 다시 읽지 않은 자리의 캐시 줄로만 이어진 덮개인데 그 자리 영어가 확실히 바뀜 → 묵은 캐시: 바로 지움
                st["drop"] += 1; self.stale_boxes.append(tuple(t.box))
                ev.append((t, "dropped", "stale-cache", None, ""))
                continue
            elif self.grow_fix and self._grown(t.box, m.box):
                # OV16 A3: 같은 문구가 지금 덮개보다 넓게(또는 크게) 읽힘 = 덮개가 원문 낱말을 다 못 덮음
                # ('리시빙 백' 상자 옆으로 'RECEIVIN'이 보임). 원문 낱말 상자에 바로 맞춤(넓어지는 쪽만이라 왔다 갔다 하지 않음)
                relayout(t, m, "grown")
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
            if t.miss == 0 and t.born != tick and ocr:
                t.prov = False                    # 다시 읽혀 확인됨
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
            if getattr(t, "prov", False) and ocr and claimed is None:
                st["drop"] += 1; ev.append((t, "dropped", "provisional", None, f"miss={t.miss}"))
                continue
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
        if self.dup_near > 0 and held:
            # O1: 같은 한글 덮개가 근처에 새로 놓이거나 옮겨 왔으면 못 잡힌 옛 덮개는 남기지 않음(같은 문구 두 개 겹쳐 보임 방지)
            keep = []
            for t in held:
                h = max(t.box[3], 1.0)
                cx, cy = t.box[0] + t.box[2] / 2, t.box[1] + t.box[3] / 2
                d = next((o for o in out if id(o) in fresh and o.key[1] == t.key[1]
                          and abs(o.box[0] + o.box[2] / 2 - cx) <= self.dup_near * max(h, o.box[3])
                          and abs(o.box[1] + o.box[3] / 2 - cy) <= self.dup_near * max(h, o.box[3])), None)
                if d is not None:
                    st["hold"] -= 1; st["drop"] += 1
                    ev[:] = [e for e in ev if not (e[0] is t and e[1] == "held")]
                    ev.append((t, "dropped", "dup", None, f"by={d.tid}"))
                else:
                    keep.append(t)
            held = keep
        self.npend = [c for c in self.npend if now - c[2] <= win]
        if ocr:
            alive = {id(t) for t in out + held}
            self.recent = [r for r in self.recent if now - r[2] <= win] + \
                [(t.key[1], tuple(t.box), now) for t in old_tracks if id(t) not in alive]
            self.last_now = now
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


# ---------------------------------------------------------------- OV14B: OCR 작업 스레드·CPU 예산
WM_APP = 0x8000
WM_OCR_DONE = WM_APP + 0x41
user32.PostThreadMessageW.argtypes = [w.DWORD, w.UINT, w.WPARAM, w.LPARAM]
user32.PostThreadMessageW.restype = w.BOOL
ctypes.windll.kernel32.GetCurrentThreadId.restype = w.DWORD


class CpuGovernor:
    """프로세스 CPU 사용을 평균 budget 코어 이하로(게임과 같이 돌기 때문). 토큰 통: 실제 시간 × budget만큼 쌓이고,
    쓴 CPU 시간(모든 스레드 합: time.process_time)만큼 빠짐. 쌓이는 양은 budget × burst_sec까지 →
    화면이 멈춰 있다가 새 글자가 나오면 잠깐은 최대 빈도로 읽고, 계속 움직이는 화면(경기 중)은 예산 안에서 읽음.
    budget <= 0이면 조절 안 함."""

    def __init__(self, budget: float = 0.75, burst_sec: float = 2.0):
        self.budget = float(budget or 0)
        self.cap = max(0.05, self.budget * float(burst_sec or 0))
        self.tokens = self.cap
        self.last = None
        self.skipped = 0

    def ok(self) -> bool:
        if self.budget <= 0:
            return True
        now, cpu = time.monotonic(), time.process_time()
        if self.last is not None:
            self.tokens = min(self.cap, self.tokens + (now - self.last[0]) * self.budget - (cpu - self.last[1]))
        self.last = (now, cpu)
        if self.tokens > 0:
            return True
        self.skipped += 1
        return False


# ---------------------------------------------------------------- 옮겨 읽기(두 번째 읽기, 2026-12-23)
def _small_changed(a: Image.Image, b: Image.Image, thr: int) -> Image.Image:
    """두 작은 회색조 그림에서 thr 넘게 다른 픽셀 = 1."""
    return ImageChops.difference(a, b).point(lambda v: 1 if v > thr else 0)


def changed_tiles(a, b, t: int, thr: int, min_px: int) -> set:
    """바뀐 타일 (열, 행) 모음. t = 작은 그림에서 타일 한 변. 기준은 changed_regions와 같음."""
    d = _small_changed(a, b, thr)
    if d.getbbox() is None:
        return set()
    sw, sh = -(-a.width // t), -(-a.height // t)
    grid = Image.new("L", (sw * t, sh * t), 0)
    grid.paste(d, (0, 0))
    cp = grid.convert("F").reduce(t).load()
    need = (max(1, min_px) - 0.5) / (t * t)
    return {(i, j) for j in range(sh) for i in range(sw) if cp[i, j] >= need}


class SecondRead:
    """멈춘 화면을 (1,1)픽셀 옮겨 한 번 더 읽어, 첫 읽기가 놓친 문구만 더하는 장치.

    왜: Windows OCR은 같은 그림에 늘 같은 답을 내서, 멈춘 화면에서 한번 놓친 글자는 몇 번을 다시 읽어도 놓칩니다.
    원본을 한 픽셀 옮겨 줄이면 글자 가장자리가 달라져 놓친 글자가 읽힙니다(실제 화면 30장: 210 → 219문구, 틀린 것 0).

    - 첫 읽기를 기다리게 하지 않음: 작업 스레드와 OCR 엔진을 따로 둠. 화면이 still_sec 동안 그대로인 타일만 읽음.
    - 무엇을 다시 읽을지: ref(두 번째로 읽은 때의 모습)와 지금이 다른 타일. 같은 화면은 한 번만 읽게 됨.
    - 합치기: 두 번째 읽기의 '매칭'만 씀(줄은 합치지 않음: 줄을 합치면 이웃 관계가 바뀌어 첫 읽기 매칭을 잃는 일이 있었음).
      첫 읽기 매칭과 겹치거나 두 읽기 중 하나라도 한글로 본 자리면 버림.
    - 유지: 그 자리 픽셀이 ref와 같거나, 덮개가 '영어 그대로'로 판정되는 동안 계속 매칭으로 내줌 → 전체 다시 읽기에 지워지지 않음.
      바뀌면 바로 버림."""
    SHIFT = 1

    def __init__(self, cfg: dict | None, o: dict):
        c = cfg or {}
        self.enabled = bool(c.get("enabled", True))
        self.still_sec = float(c.get("still_sec", 0.5))
        self.motion_max = float(c.get("motion_max", 0.3))       # 이보다 많은 타일이 움직이면(경기 중) 안 읽음
        self.repeat_sec = float(c.get("repeat_sec", 8.0))       # 같은 타일은 이 시간 안에
        self.repeat_max = int(c.get("repeat_max", 3))           #   이 횟수까지만(깜빡이는 버튼 자리를 끝없이 읽지 않게)
        self.motion_gap = float(c.get("motion_gap_sec", 3.0))   # 일부라도 움직이는 화면에서는 이 간격보다 자주 읽지 않음
        self.s = max(1, int(o.get("diff_scale", 4)))
        self.t = max(1, int(o.get("tile", 128)) // self.s)
        self.thr = int(o.get("diff_threshold", 24)); self.min_px = int(o.get("min_changed_px", 3))
        self.cost = 0.4             # 두 번째 읽기 한 번의 CPU 초(재면서 고침)
        self.reads = 0
        self.reset()

    def reset(self):
        self.ref = None             # 타일마다 '두 번째로 읽은 때의 모습'(작은 회색조)
        self.known: set = set()     # ref가 있는 타일
        self.lines = []             # 두 번째 읽기 줄
        self.found = []             # 두 번째 읽기 매칭
        self.prev = None            # 지난 갱신의 작은 그림
        self.moved_at: dict = {}    # 타일 → 마지막으로 바뀐 시각
        self.hist: dict = {}        # 타일 → 두 번째로 읽은 시각들
        self.t_read = -1e9          # 마지막으로 읽기를 맡긴 시각
        self.gen = getattr(self, "gen", 0) + 1      # 바뀌면 돌고 있던 읽기 결과를 버림

    def grid(self, small):
        return -(-small.width // self.t), -(-small.height // self.t)

    def watch(self, small, now: float):
        """갱신마다: 어느 타일이 언제 바뀌었는지."""
        if self.prev is None or self.prev.size != small.size:
            self.reset()
            sw, sh = self.grid(small)
            self.moved_at = {(i, j): now for i in range(sw) for j in range(sh)}
        else:
            for k in changed_tiles(self.prev, small, self.t, self.thr, self.min_px):
                self.moved_at[k] = now
        self.prev = small

    def want(self, small, now: float) -> set:
        """지금 두 번째로 읽을 타일(없으면 빈 집합)."""
        if not self.enabled or self.prev is None:
            return set()
        n = len(self.moved_at)
        moving = {k for k, v in self.moved_at.items() if now - v < self.still_sec}
        if len(moving) > self.motion_max * n or (moving and now - self.t_read < self.motion_gap):
            return set()
        need = set(self.moved_at) - self.known
        if self.ref is not None:
            diff = changed_tiles(self.ref, small, self.t, self.thr, self.min_px) & self.known
            if now - self.t_read < self.repeat_sec:
                # 읽은 뒤 눈에 띄게 바뀐 타일만. 배경 밝기가 천천히 흘러 조금씩 달라진 것은 repeat_sec마다 한 번만
                diff = {k for k in diff if self.moved_at[k] > (self.hist.get(k) or [-1e9])[-1]}
            need |= diff
        need -= moving
        return {k for k in need if sum(now - x < self.repeat_sec for x in self.hist.get(k, ())) < self.repeat_max}

    def rects(self, tiles: set, W: int, H: int):
        """읽을 사각형. 타일이 화면의 40%를 넘으면 화면 전체로 한 번에."""
        if len(tiles) > 0.4 * len(self.moved_at):
            return [(0, 0, W, H)]
        ts = self.t * self.s
        out = []; left = set(tiles)
        while left:
            st = [left.pop()]; g = list(st)
            while st:
                a, b = st.pop()
                for q in ((a + 1, b), (a - 1, b), (a, b + 1), (a, b - 1), (a + 1, b + 1), (a - 1, b - 1), (a + 1, b - 1), (a - 1, b + 1)):
                    if q in left:
                        left.discard(q); st.append(q); g.append(q)
            x0 = min(k[0] for k in g); x1 = max(k[0] for k in g); y0 = min(k[1] for k in g); y1 = max(k[1] for k in g)
            out.append((x0 * ts, y0 * ts, min(W, (x1 + 1) * ts), min(H, (y1 + 1) * ts)))
        if len(out) > 6:            # 잘게 흩어짐 → 한 번에(조각마다 부르는 비용이 더 큼)
            return [(0, 0, W, H)]
        return out

    def _tiles_of(self, r):
        ts = self.t * self.s
        return {(i, j) for i in range(int(r[0]) // ts, -(-int(r[2]) // ts)) for j in range(int(r[1]) // ts, -(-int(r[3]) // ts))}

    def begin(self, tiles: set, rects, now: float):
        """읽기를 시작한 때 적어 둠. 돌려주는 값은 작업에 붙여 두었다가 done에 넘김."""
        cover = set()
        for r in rects:
            cover |= self._tiles_of(r)
        moving = {k for k, v in self.moved_at.items() if now - v < self.still_sec}
        cover = {k for k in cover if k in self.moved_at and k not in moving}      # 움직이는 타일은 읽은 것으로 치지 않음
        for k in cover | tiles:
            self.hist[k] = [x for x in self.hist.get(k, ()) if now - x < self.repeat_sec] + [now]     # 마지막 값은 늘 남음
        self.reads += 1; self.t_read = now
        return self.gen, cover

    def _same(self, box, small, pad: int = 1) -> bool:
        """박스 자리의 지금 모습이 두 번째로 읽은 때와 같은지."""
        if self.ref is None or self.ref.size != small.size:
            return False
        s = self.s
        b = (max(0, int(box[0]) // s - pad), max(0, int(box[1]) // s - pad),
             min(small.width, int(box[0] + box[2]) // s + 1 + pad), min(small.height, int(box[1] + box[3]) // s + 1 + pad))
        if b[2] <= b[0] or b[3] <= b[1]:
            return False
        d = _small_changed(self.ref.crop(b), small.crop(b), self.thr)
        return d.histogram()[1] < self.min_px

    def done(self, token, results, small, W: int, H: int, match) -> bool:
        """작업 스레드 결과 받기(small = 읽은 그림). match(줄) → 매칭 결과. 그사이 초기화됐으면 버림."""
        gen, cover = token
        if gen != self.gen:
            return False
        if self.ref is None:
            self.ref = small.copy()
        elif self.ref.size != small.size:
            return False
        for i, j in cover:
            b = (i * self.t, j * self.t, min(small.width, (i + 1) * self.t), min(small.height, (j + 1) * self.t))
            self.ref.paste(small.crop(b), b[:2])
        self.known |= cover
        for r, ls in results:
            self.lines = [ln for ln in self.lines if not _hits(ln.box, r)] + list(ls)
        # 움직이는 타일에 걸친 줄은 믿지 않음(ref가 없는 자리)
        self.lines = [ln for ln in self.lines if self._tiles_of((ln.box[0], ln.box[1], ln.box[0] + ln.box[2], ln.box[1] + ln.box[3])) <= self.known
                      and self._same(ln.box, small)]
        self.found = list(match(self.lines, W, H).matches) if self.lines else []
        return True

    def seen(self, box, small) -> bool:
        """그 자리를 두 번째 읽기가 지금 모습 그대로 이미 봤는지."""
        return self._tiles_of((box[0], box[1], box[0] + box[2], box[1] + box[3])) <= self.known and self._same(box, small)

    def drop(self, rs):
        """그 자리(x0, y0, x1, y1)의 두 번째 읽기 결과를 버림(빠른 확인·묵은 캐시가 '글자 사라짐'으로 본 자리)."""
        self.found = [m for m in self.found if not any(_hits(m.box, r) for r in rs)]
        self.lines = [ln for ln in self.lines if not any(_hits(ln.box, r) for r in rs)]

    def extras(self, first, first_lines, small, held) -> list:
        """첫 읽기 매칭(first)에 더할 두 번째 읽기 매칭. held(m): 그 매칭의 덮개가 있고 영어가 그대로인지."""
        keep = []; out = []
        han = None
        for m in self.found:
            if not (self._same(m.box, small) or held(m)):
                continue                    # 자리 픽셀이 바뀜 → 바로 버림(다시 멈추면 다시 읽음)
            keep.append(m)
            if not (m.ko or "").strip() or any(_box_ov(m.box, f.box) > 0.1 for f in first):
                continue
            if han is None:
                han = [(q.x, q.y, q.w, q.h) for ln in list(first_lines) + self.lines for q in ln.words
                       if is_hangul_w(q) or getattr(ln, "src", "").endswith("-hangul")]
            if any(_box_ov(b, h) > 0.15 for b in (m.line_boxes or [m.box]) for h in han):
                continue
            out.append(m)
        self.found = keep
        return out


def _box_ov(a, b) -> float:
    """두 (x, y, w, h)의 겹친 넓이 / 작은 쪽 넓이."""
    ix = min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0]); iy = min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1])
    return 0.0 if ix <= 0 or iy <= 0 else ix * iy / max(1.0, min(a[2] * a[3], b[2] * b[3]))


class OcrJob:
    """갱신 한 번 몫: 캡처한 그림·다시 읽을 사각형·결과. shift = 옮겨 읽기 픽셀(첫 읽기 0), small = 비교용 작은 그림."""
    __slots__ = ("img", "reg", "rects", "why", "now", "t0", "ratio", "full", "results", "ocr_ms", "err", "tb",
                 "shift", "small", "token", "cpu")

    def __init__(self, img, reg, rects, why, now, t0, ratio, full, shift=0, small=None, token=None):
        self.img, self.reg, self.rects, self.why, self.now, self.t0, self.ratio, self.full = \
            img, reg, rects, why, now, t0, ratio, full
        self.results = []; self.ocr_ms = 0.0; self.err = None; self.tb = ""
        self.shift = shift; self.small = small; self.token = token; self.cpu = 0.0

    def read(self, ocr, factor):
        """rects를 읽어 results에 담음(작업 스레드 또는 같은 스레드)."""
        W, H = self.img.size; s = self.shift
        c = time.process_time(); t = time.perf_counter()
        for r in self.rects:
            b = (r[0] + s, r[1] + s, r[2], r[3])
            crop = self.img if b == (0, 0, W, H) else self.img.crop(b)
            self.results.append((r, ocr.recognize(crop, offset=(b[0], b[1]), factor=factor)))
        self.ocr_ms = (time.perf_counter() - t) * 1000
        self.cpu = time.process_time() - c


class OcrWorker:
    """OCR 전용 스레드 하나. 한 번에 작업 하나(submit은 idle일 때만). 끝나면 notify()로 메인 스레드에 알림
    (실제 프로그램: 메인 스레드에 WM_OCR_DONE 메시지, 재생 도구: 큐). 결과는 take()로 꺼냄."""

    def __init__(self, ocr, factor: float, notify):
        self.ocr, self.factor, self.notify = ocr, factor, notify
        self.lock = threading.Lock()
        self.cv = threading.Condition(self.lock)
        self.job = None          # 처리 중
        self.done = None         # 끝나고 아직 안 꺼낸 것
        self.stop = False
        self.th = threading.Thread(target=self._loop, name="ocr-worker", daemon=True)
        self.th.start()

    @property
    def busy(self) -> bool:
        return self.job is not None or self.done is not None

    def submit(self, job: OcrJob):
        with self.cv:
            self.job = job
            self.cv.notify()

    def take(self):
        with self.lock:
            j, self.done = self.done, None
            return j

    def close(self, timeout: float = 3.0):
        with self.cv:
            self.stop = True
            self.cv.notify()
        self.th.join(timeout)

    def _loop(self):
        while True:
            with self.cv:
                while self.job is None and not self.stop:
                    self.cv.wait()
                if self.stop:
                    return
                job = self.job
            t = time.perf_counter()
            try:
                job.read(self.ocr, self.factor)
            except BaseException as e:      # 메인 스레드에서 보고
                job.err = e; job.tb = traceback.format_exc()
            job.ocr_ms = (time.perf_counter() - t) * 1000
            with self.lock:
                self.done, self.job = job, None
            try:
                self.notify()
            except Exception:
                pass


class App:
    HK = {"toggle": 1, "scan": 2, "mode": 3, "force_unknown": 4, "quit": 5, "record": 6}
    TRAY_RECORD, TRAY_TOGGLE, TRAY_QUIT = 1, 2, 3
    second = None; worker2 = None; ocr2 = None      # 옮겨 읽기(SecondRead)
    full_small = None; last_real_full = -1e9        # 마지막 전체 읽기 때의 모습(주기 전체 다시 읽기 건너뛰기용)
    unk_wait = None                                 # 기록을 기다리는 모르는 줄 {키: (블록, 처음 본 시각)}

    def __init__(self, args):
        self.args = args
        self.cfg = load_app_config(args.config)
        self.mode = (args.mode or self.cfg.get("mode", "B")).upper()
        self.active = True
        self.matcher = Matcher(self.cfg["dict"], self.cfg)      # 시작할 때 사전을 다시 읽음
        self.store = UnknownStore(self.cfg["unknown"], self.cfg.get("unknown_crops") or "")
        self.store.configure(self.cfg)
        # 1223: 시작·다시 시작·캡처 재연결 직후 몇 초는 화면에 이전 창(브라우저·게임 목록)이 남아 있을 수 있어 unknown에 적지 않음
        self.quiet_sec = float(self.cfg.get("unknown_quiet_sec", 8) or 0)
        self.quiet_until = time.monotonic() + self.quiet_sec
        self.cap_gen = 0
        self.ocr = Ocr(self.cfg.get("ocr_lang", ["en-US", "en", "*"]), self.cfg.get("ocr_width", 2560), self.cfg.get("ocr_secondary", ["ko"]),
                       gray=bool(self.cfg.get("ocr_gray", True)))
        if not is_english(self.ocr.lang):
            _ocr_missing_notice(english_missing_message(self.ocr.lang), self.ocr.lang)
        else:
            _write_ocr_status({"status": "ok", "engine": self.ocr.lang})
        # OV14B: OCR은 작업 스레드에서(갱신 루프·단축키가 OCR에 막히지 않게) + CPU 예산(코어 수)으로 갱신 빈도 조절
        self.worker = None
        self.main_tid = None
        self.cpu_gov = CpuGovernor(self.cfg.get("overlay", {}).get("cpu_budget", 0.75),
                                   self.cfg.get("overlay", {}).get("cpu_burst_sec", 2.0))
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
        sc = o.get("second_read", {}) or {}
        self.second = SecondRead(sc, o) if sc.get("enabled", True) else None
        self.second_err = 0
        tc = o.get("trace", {})
        tpath = tc.get("path", os.path.join("work", "overlay_trace.tsv"))
        # 진단 기록(OV6b): 실제 화면을 읽을 때만(--source 시험 이미지는 기록 안 함)
        self.trace = TraceLog(_dpath(tpath), tc.get("max_mb", 16),
                              tc.get("keep", 2), tc.get("enabled", True) and not args.source)
        self.trace_tick = 0
        self.require_game = bool(self.cfg.get("require_game_foreground", True)) and self.source_img is None
        self.gamewin = GameWindow(self.cfg.get("game_exes", GAME_EXES))
        self.region = None       # 지금 읽는 영역(캡처 화면 좌표 x0, y0, x1, y1) = 매든 창과 화면의 겹친 곳
        self.paused = None       # 매든 창이 맨 앞이 아니라 쉬는 중이면 그 이유
        self.last_sig = None     # 마지막으로 화면에 올린 덮개 묶음(같으면 다시 안 그림)
        self.last_full = 0.0     # 모드 B: 마지막 전체 다시 읽기 시각(time.monotonic)
        self.panel_until = 0.0
        self.timer = 0
        # R1: 녹화용 모드·복구·진단
        self.record = False                                        # 지금 녹화용 모드인지(창 만든 뒤 설정값으로 켬)
        self.record_cfg = bool(self.cfg.get("record_mode", False))
        self.wgc = None                                            # 게임 창 캡처(WgcWindowCapture), 녹화용 모드에서만
        self.wgc_retry = 0.0
        self.game_rect = None                                      # 매든 창 클라이언트 영역(화면 좌표)
        self.panel = self.overlay = self.tray = None
        self.dwm = set()
        self.next_health = 0.0
        self.tick_errors = 0
        self.err_seen: dict = {}
        dc = self.cfg.get("debug_dump_ocr_input", {}) or {}
        self.dump_cfg = dc if dc.get("enabled", False) else None   # 시험용: OCR에 넣는 그림을 파일로 남김(기본 끔)
        self.dump_n = 0
        print(f"[시작] 한글 오버레이 {VERSION} / 모드 {self.mode} / OCR {self.ocr.label} / 화면 {W}x{H} / 사전 {len(self.matcher.entries)}개 "
              f"{self.matcher.counts()} / 캡처 {'이미지 ' + args.source if self.source_img else type(self.cap).__name__}",
              flush=True)

    # --- 공통
    def grab(self) -> Image.Image:
        if self.source_img is not None:
            return self.source_img
        img = None
        # OV14B: 기다림 150 → 20ms. DXGI는 지난번 뒤로 화면이 바뀌었으면 곧바로 최신 화면을 주고, 시간이 다 되면
        # '안 바뀜'이라 직전 화면을 씀 → 멈춘 화면(메뉴)에서 갱신마다 150ms씩 그냥 기다리던 것을 없앰.
        wait = int(self.cfg.get("capture", {}).get("dxgi_wait_ms", 20))
        for _ in range(10):
            img = self.cap.grab(wait)
            if img is not None:
                break
        gen = getattr(self.cap, "gen", 0)
        if gen != self.cap_gen:             # 캡처가 끊겼다 이어짐
            self.cap_gen = gen
            self._quiet()
        return img

    def _quiet(self):
        """지금부터 quiet_sec초 동안 unknown 기록을 쉼(번역은 그대로 함)."""
        self.quiet_until = time.monotonic() + self.quiet_sec

    def _store_unknown(self, res, img, t_shot: float, small=None) -> int:
        """모르는 줄 기록. 기록 문제로 덮개 갱신이 멈추지 않게 예외를 밖으로 내지 않음. 새 줄 수를 돌려줌.
        옮겨 읽기가 켜져 있으면 바로 적지 않고, 두 번째 읽기가 그 자리를 본 뒤(또는 4초 뒤·화면에서 사라질 때) 적음.
        두 번째 읽기로 맞은 줄은 적지 않음. 두 번째 읽기에서만 나온 줄은 아예 여기 오지 않음."""
        if t_shot < self.quiet_until:       # 화면을 찍은 시각 기준(늦게 끝난 OCR 결과도 거름)
            self.unk_wait = {}
            return 0
        try:
            blocks = res.unknowns
            sec = self.second
            if sec is not None and small is not None:
                w0 = self.unk_wait or {}
                cur = {b.key: b for b in blocks if not any(_box_ov(b.box, m.box) > 0.3 for m in sec.found)}
                self.unk_wait = {k: (b, w0[k][1] if k in w0 else t_shot, w0[k][2] if k in w0 else False) for k, b in cur.items()}
                gone = [v[0] for k, v in w0.items() if k not in cur and not v[2]
                        and not any(_box_ov(v[0].box, m.box) > 0.3 for m in sec.found)]
                blocks = []
                for k, (b, t, ok) in list(self.unk_wait.items()):
                    if ok or t_shot - t >= 4.0 or sec.seen(b.box, small):
                        self.unk_wait[k] = (b, t, True); blocks.append(b)
                new0 = self.store.add(gone, img, source="live-B") if gone else 0
            else:
                new0 = 0
            new = new0 + self.store.add(blocks, img, source="live-B", continuous=True)
            self.store.save(force=False)
            return new
        except Exception as e:
            self._report_error("unknown 기록", e)
            return 0

    def _flush_unknown(self):
        """기다리던 모르는 줄을 적음(매든 창에서 나갈 때·끝낼 때)."""
        w0, self.unk_wait = self.unk_wait or {}, {}
        try:
            bs = [v[0] for v in w0.values() if not v[2] and v[1] >= self.quiet_until]
            if bs:
                self.store.add(bs, None, source="live-B")
        except Exception as e:
            self._report_error("unknown 기록", e)

    def game_region(self):
        """읽을 영역(캡처 화면 좌표). 매든 창이 맨 앞이 아니면 None(OV5: 다른 창의 글을 읽지 않음)."""
        W, H = self.screen[2], self.screen[3]
        if not self.require_game:
            return (0, 0, W, H)
        r = self.gamewin.foreground_rect()
        self.game_rect = r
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
        self._flush_unknown()
        self.store._present = set()
        self.store.save(force=False)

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
            self._quiet()
        if self.record:
            # R1 녹화용 모드: 매든 창 하나만 캡처(위에 겹친 오버레이 창은 안 들어옴). 이때 오버레이는 캡처 제외가
            # 풀려 있으므로 모니터 캡처(DXGI)로 대신하면 자기 상자를 읽게 됨 → 실패해도 대신하지 않고 그 tick은 쉼.
            img = self.grab_game_window(reg)
            if img is None:
                return None, None
            self._dump(img, "rec")
            return img, reg
        img = self.grab()
        if img is None:
            return None, None
        if reg != (0, 0, img.width, img.height):
            img = img.crop(reg)
        self._dump(img, "dxgi")
        return img, reg

    # --- R1 녹화용 모드
    def grab_game_window(self, reg):
        """매든 창 클라이언트 영역 중 reg(캡처 화면 좌표) 부분 그림. 실패하면 None."""
        r, hwnd = self.game_rect, self.gamewin.hwnd
        if r is None or not hwnd:
            return None
        if self.wgc is None:
            if time.monotonic() < self.wgc_retry:
                return None
            try:
                from wgc_capture import WgcWindowCapture
                cc = self.cfg.get("capture", {})
                self.wgc = WgcWindowCapture(cc.get("wgc_wait_ms", 40))
            except Exception as e:
                self.wgc_retry = time.monotonic() + 3.0
                self._report_error("WGC 준비", e)
                return None
        try:
            img = self.wgc.grab(hwnd)
        except Exception as e:
            self._report_error("WGC 캡처", e)
            try:
                self.wgc.close()
            except Exception:
                pass
            self.wgc = None; self.wgc_retry = time.monotonic() + 1.0
            return None
        if self.wgc.border_off is False and not getattr(self, "_warned_border", False):
            self._warned_border = True
            print("[녹화용] 이 Windows에서는 캡처 테두리(노란 선)를 끌 수 없어 매든 창 둘레에 보일 수 있습니다.", flush=True)
        if img is None or img.size != (r[2] - r[0], r[3] - r[1]):
            return None             # 아직 프레임이 없거나 창 크기가 바뀌는 중
        ox, oy = self.origin
        box = (reg[0] + ox - r[0], reg[1] + oy - r[1], reg[2] + ox - r[0], reg[3] + oy - r[1])
        if box != (0, 0, img.width, img.height):
            img = img.crop(box)
        return img

    def set_record(self, on: bool, why: str = "") -> bool:
        """녹화용 모드 켜기/끄기. 켤 때는 캡처를 게임 창 캡처로 먼저 바꾼 뒤 캡처 제외를 풀고,
        끌 때는 캡처 제외를 먼저 다시 건 뒤 모니터 캡처로 돌아갑니다(어느 순간에도 자기 상자를 읽지 않게)."""
        on = bool(on)
        if on == self.record:
            return True
        if on:
            if self.source_img is not None or not self.require_game:
                print("[녹화용] 켜지 못함: require_game_foreground가 꺼져 있으면 읽을 창(매든)을 정할 수 없습니다.", flush=True)
                return False
            try:
                if self.wgc is None:
                    from wgc_capture import WgcWindowCapture
                    self.wgc = WgcWindowCapture(self.cfg.get("capture", {}).get("wgc_wait_ms", 40))
            except Exception as e:
                self._report_error("녹화용 모드(WGC 준비)", e)
                print("[녹화용] 켜지 못함: Windows Graphics Capture를 쓸 수 없어 예전 방식(캡처 제외)으로 둡니다.", flush=True)
                self.wgc = None
                return False
            self.record = True
            for win in (self.panel, self.overlay):
                if win is not None:
                    win.set_exclude(False)
        else:
            for win in (self.panel, self.overlay):
                if win is not None:
                    win.set_exclude(True)
            self.record = False
            if self.cap is not None:
                self.cap.reset()        # 모니터 캡처를 새로 연결(녹화용 모드 동안 쌓인 옛 화면을 쓰지 않게)
            if self.wgc is not None:
                try:
                    self.wgc.close()
                except Exception:
                    pass
                self.wgc = None
        self.lines = []; self.prev_small = None; self.last_full = 0.0
        self.tracker.reset(); self.last_sig = None; self.region = None
        self._second_reset()
        aff = ", ".join(f"0x{win.affinity():X}" for win in (self.panel, self.overlay) if win is not None)
        print(f"[녹화용] {'켬: OBS 디스플레이 캡처에 한글 상자가 보이고, 오버레이는 매든 창만 캡처' if on else '끔: 예전처럼 캡처 제외 + 모니터 캡처'}"
              f"{(' (' + why + ')') if why else ''} / 창 캡처 설정 {aff}", flush=True)
        self.trace.row(time.monotonic(), self.trace_tick, "RECORD", reason="on" if on else "off", extra=why)
        self._tray_tip()
        return True

    def _tray_tip(self):
        if self.tray is not None:
            self.tray.set_tip("매든 한글 오버레이" + (" · 녹화용 모드" if self.record else "") + ("" if self.active else " · 꺼짐"))

    def _dump(self, img, kind):
        """시험용(debug_dump_ocr_input.enabled): OCR에 넣는 그림을 그대로 파일로 남김(자기 상자가 들어가는지 확인)."""
        c = self.dump_cfg
        if c is None or self.dump_n >= int(c.get("max", 40)):
            return
        d = c.get("dir", os.path.join("work", "ocr_input_dump"))
        d = _dpath(d)
        try:
            os.makedirs(d, exist_ok=True)
            self.dump_n += 1
            sc = float(c.get("scale", 0.5))
            im = img.resize((max(1, int(img.width * sc)), max(1, int(img.height * sc)))) if sc != 1 else img
            im.save(os.path.join(d, f"{self.dump_n:04d}_{kind}_{datetime.datetime.now():%H%M%S_%f}.png"))
        except Exception as e:
            self._report_error("OCR 입력 저장", e)

    def _report_error(self, where: str, e: BaseException):
        """오류를 로그에 남김. 같은 오류는 처음 3번만 traceback 전체, 그 뒤로는 50번마다 한 줄."""
        import re
        k = re.sub(r"\d+", "#", f"{where}:{type(e).__name__}:{e}")[:200]     # 숫자만 다른 같은 오류는 하나로 셈
        n = self.err_seen.get(k, 0) + 1
        self.err_seen[k] = n
        if n <= 3:
            print(f"[오류] {where}: {e!r}\n" + traceback.format_exc().rstrip(), flush=True)
        elif n % 50 == 0:
            print(f"[오류] {where}: {e!r} (같은 오류 {n}번째)", flush=True)

    # --- R1 DWM 재시작·창 잃음 복구
    def health_check(self, force: bool = False):
        """2초마다: dwm.exe 프로세스 번호가 바뀌었는지(DWM 재시작), 창이 살아 있는지, 캡처 설정이 그대로인지."""
        now = time.monotonic()
        if not force and now < self.next_health:
            return
        self.next_health = now + 2.0
        why = None
        try:
            pids = game_pids(("dwm.exe",))
        except Exception:
            pids = set()
        if self.dwm and pids and pids != self.dwm:
            why = f"DWM 다시 시작 감지(dwm.exe {sorted(self.dwm)} → {sorted(pids)})"
        if pids:
            self.dwm = pids
        if why is None:
            for win in (self.panel, self.overlay):
                if win is None:
                    continue
                if not win.alive():
                    why = f"창 잃음({win.title})"; break
                if win.broken:
                    why = f"창 그리기 실패({win.title})"; break
                if win.aff_ok and win.affinity() != win.want_affinity:
                    why = f"캡처 설정 풀림({win.title} 0x{win.affinity():X}, 원래 0x{win.want_affinity:X})"; break
        if why:
            self.recover(why)

    def recover(self, why: str):
        print(f"[복구] {why} → 창·캡처를 다시 준비합니다", flush=True)
        self.trace.row(time.monotonic(), self.trace_tick, "RECOVER", reason=why[:60])
        ok = True
        for win in (self.panel, self.overlay):
            if win is None:
                continue
            try:
                if win.recover():
                    print(f"[복구] {win.title} 창을 다시 만듦(캡처 설정 0x{win.affinity():X})", flush=True)
            except Exception as e:
                ok = False
                self._report_error("창 복구", e)
        if self.cap is not None:
            self.cap.reset()
        if self.wgc is not None:
            try:
                self.wgc.close()
            except Exception:
                pass
            self.wgc = None; self.wgc_retry = 0.0      # 다음 tick에 새 장치·세션으로 다시 만듦
        self.lines = []; self.prev_small = None; self.last_full = 0.0
        self.tracker.reset(); self.last_sig = None; self.region = None
        self._second_reset()
        self.tick_errors = 0
        if not ok:
            self.next_health = time.monotonic() + 1.0     # 창을 못 만들었으면(DWM이 아직 안 올라옴) 곧 다시
        return ok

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
        """갱신(타이머마다). OV14B: 캡처·바뀐 곳 고르기는 여기(메인 스레드), OCR은 작업 스레드(self.worker)에 맡기고
        끝나면 on_ocr_done → _finish_tick(매칭·덮개 결정·그리기). OCR이 아직 도는 중이면 이번 타이머는 건너뜀
        (매든 창이 맨 앞인지만 확인). CPU 예산(overlay.cpu_budget 코어)을 넘었으면 이번 타이머는 쉼."""
        if self.worker is not None and self.worker.busy:
            if self.require_game and self.game_region() is None:
                self._pause("매든 창이 맨 앞이 아니라 번역을 멈춤(매든 창을 누르면 다시 시작)")
            self.tick_missed = True          # OCR이 끝나면 다음 타이머를 기다리지 않고 바로 다음 갱신
            if not self.paused:
                return self._fast_tick()     # OV16 A2: OCR을 기다리는 동안 사라진 글자의 덮개만 빨리 지움
            return None
        if (self.main_tid is not None or self._ocr_async()) and not self.cpu_gov.ok():
            return None          # (재생 도구의 가상 시계처럼 같은 스레드에서 차례로 부를 때는 조절 안 함)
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
            if not rects and self._look_same(small) and now - self.last_real_full < o.get("full_skip_max_sec", 60):
                self.last_full = now        # 그림이 마지막 전체 읽기 때와 똑같음 → 다시 읽어도 같은 답이라 건너뜀
            else:
                rects = [full_rect]; why = "주기 전체"       # 놓친 변화가 있어도 몇 초 안에 저절로 바로잡힘
        if self.second is not None:
            self.second.watch(small, now)
            self._maybe_second(img, reg, small, now)
        if not rects and not self.tracker.busy():
            return None     # 기준 그림(prev_small)은 그대로: 천천히 바뀌는 글자(서서히 나타남)도 쌓이면 잡힘
        if not rects:
            why = "고정 판정"     # 남겨 둔 덮개가 있으면 OCR 없이 매칭·고정 판정만 다시(오래 남지 않게)
        if rects and rects != [full_rect]:
            rects = expand_rects(rects, self.lines, W, H)
            if sum((r[2] - r[0]) * (r[3] - r[1]) for r in rects) > o.get("full_screen_ratio", 0.6) * W * H:
                rects = [full_rect]; why = "넓어서 전체"
        if rects == [full_rect]:
            self.last_full = self.last_real_full = now
            self.prev_small = small.copy()      # 뒤에 조각이 붙으므로 따로 둠(small은 옮겨 읽기·건너뛰기 판정에도 씀)
            self.full_small = small
        else:
            # 기준 그림은 '마지막으로 OCR한 때의 모습': 다시 읽은 사각형만 새 그림으로 바꿈
            s = max(1, int(o.get("diff_scale", 4)))
            for r in rects:
                b = (r[0] // s, r[1] // s, -(-r[2] // s), -(-r[3] // s))
                self.prev_small.paste(small.crop(b), b[:2])
        job = OcrJob(img, reg, rects, why, now, t0, ratio, rects == [full_rect], small=small)
        if rects and self._ocr_async():
            if self.worker is None:
                self.worker = OcrWorker(self.ocr, self.factor, lambda: self._post_done())
            self.worker.submit(job)          # 끝나면 on_ocr_done
            return None
        job.read(self.ocr, self.factor)
        return self._finish_tick(job)

    # --- 옮겨 읽기(두 번째 읽기)
    def _look_same(self, small) -> bool:
        """지금 그림이 마지막 전체 읽기 때와 똑같고, 덮개 쪽에도 다음 전체 읽기를 기다리는 것이 없음."""
        f = self.full_small
        if f is None or f.size != small.size or not self.tracker.settled():
            return False
        return ImageChops.difference(f, small).getextrema()[1] <= 2

    def _second_reset(self):
        self.full_small = None
        if self.second is not None:
            self.second.reset()

    def _maybe_second(self, img, reg, small, now):
        """화면이 멈춰 있고 아직 두 번째로 안 읽은 자리가 있으면 읽기를 맡김. CPU 예산에 여유가 있을 때만
        (다음 화면의 첫 읽기 몫은 남겨 둠)."""
        sec = self.second
        if self.worker2 is not None and self.worker2.busy:
            return
        tiles = sec.want(small, now)
        if not tiles:
            return
        g = self.cpu_gov
        if self.main_tid is not None and g.budget > 0 and g.tokens < min(0.95 * g.cap, sec.cost + 0.4):
            return
        W, H = img.size
        rects = sec.rects(tiles, W, H)
        if rects != [(0, 0, W, H)]:
            rects = expand_rects(rects, self.lines + sec.lines, W, H)
        job = OcrJob(img, reg, rects, "옮겨 읽기", now, time.perf_counter(), 0.0, False, shift=sec.SHIFT, small=small,
                     token=sec.begin(tiles, rects, now))
        if self.ocr2 is None:
            mk = getattr(self.ocr, "clone", None)       # 엔진을 따로 둠: 첫 읽기가 두 번째 읽기를 기다리지 않게
            self.ocr2 = mk() if mk else self.ocr
        if self._ocr_async():
            if self.worker2 is None:
                self.worker2 = OcrWorker(self.ocr2, self.factor, lambda: self._post_done())
            self.worker2.submit(job)
            return
        job.read(self.ocr2, self.factor)
        self._finish_second(job)

    def _finish_second(self, job):
        """두 번째 읽기 결과 받기. 화면이 그대로면 바로 더해 그리고, 바뀌었으면 다음 첫 읽기 때 픽셀이 같은 것만 더해짐."""
        sec = self.second
        if sec is None:
            return None
        if job.err is not None:
            self.second_err += 1
            print(f"[오류] 옮겨 읽기: {job.err!r}" + (f"\n{job.tb.rstrip()}" if self.second_err <= 2 else ""), flush=True)
            if self.second_err >= 5:
                print("[옮겨 읽기] 오류가 이어져 이번 실행에서는 끕니다(첫 읽기만 씀).", flush=True)
                self.second = None
            return None
        self.second_err = 0
        sec.cost = 0.5 * sec.cost + 0.5 * min(2.0, job.cpu)
        if job.reg != self.region or self.paused or not self.active or self.mode != "B":
            return None
        W, H = job.img.size
        if not sec.done(job.token, job.results, job.small, W, H, self.matcher.match):
            return None
        if self.worker is not None and self.worker.busy:
            return None                 # 돌고 있는 첫 읽기가 끝날 때 같이 그림
        now = time.monotonic()
        img, reg = self.grab_region()
        if img is None or reg != self.region or self.prev_small is None:
            return None
        small = img.convert("L"); small = small.reduce(sec.s) if sec.s > 1 else small
        if self.prev_small.size != small.size or changed_tiles(self.prev_small, small, sec.t, sec.thr, sec.min_px):
            return None                 # 그사이 화면이 바뀜 → 다음 갱신이 새로 읽으면서 처리
        return self._finish_tick(OcrJob(img, reg, [], "옮겨 읽기", now, time.perf_counter(), 0.0, False, small=small))

    def _add_second(self, res, img, small) -> list:
        """첫 읽기 매칭 + 두 번째 읽기에서만 맞은 매칭."""
        shown = [m for m in res.matches if (m.ko or "").strip()]     # 그릴 한글이 없는 매칭은 빈 상자를 그리지 않음
        sec = self.second
        if sec is None or not sec.found or small is None:
            return shown
        tr = self.tracker
        tr._ink_cache = {}

        def held(m):
            t = next((t for t in tr.tracks if t.key == _mkey(m) and _box_ov(t.box, m.box) > 0.5), None)
            return t is not None and tr._unchanged(t, img)
        return shown + sec.extras(res.matches, self.lines, small, held)

    def _fast_tick(self):
        """OV16 A2: OCR 작업 스레드가 도는 동안의 빠른 확인(OCR·매칭 없음). 새 화면을 잡아 tracker.fast_check로
        장면 전환·글자 사라짐만 보고 덮개를 지운 뒤 다시 그림. 설정 overlay.stable.fast_check(기본 켬),
        fast_check_sec(최소 간격, 기본 0.12초). 진단 기록 refresh=fast(재생 도구가 OCR 갱신으로 세지 않음)."""
        tr = self.tracker
        if not getattr(tr, "fast_on", False) or not tr.tracks or self.mode != "B" or not self.active:
            return None
        now = time.monotonic()
        if now - getattr(self, "last_fast", -1e9) < getattr(tr, "fast_sec", 0.12):
            return None
        if self.main_tid is not None and not self.cpu_gov.ok():
            return None          # CPU 예산을 넘었으면 쉼(OCR 갱신과 같은 조절)
        self.last_fast = now
        t0 = time.perf_counter()
        img, reg = self.grab_region()
        if img is None or reg != self.region:
            return None
        if not tr.fast_check(img, now):
            return None
        W, H = img.size
        self._after_track(W, H)
        plans = [p for _, _, p in tr.shown]
        sig = tuple(id(p) for p in plans)
        layer = None
        if sig != self.last_sig:
            layer = render_plans(img.size, plans)
            self.overlay.show_image(layer, self.origin[0] + reg[0], self.origin[1] + reg[1])
            self.last_sig = sig
        self.last_plans = plans
        if self.trace.enabled:
            self._trace_refresh(now, "빠른 확인", [], 0.0, 0, layer is not None, t0)
        print(f"[B] 빠른 확인: {'장면 전환' if tr.scene_cut else '글자 사라짐'} 덮개 {tr.stats.get('drop', 0)}개 지움 / "
              f"남음 {len(plans)} / {int((time.perf_counter() - t0) * 1000)}ms", flush=True)
        return layer

    # --- OV14B: OCR 작업 스레드 연결
    def _ocr_async(self) -> bool:
        """작업 스레드를 쓸지: 설정 overlay.ocr_thread(기본 켬) + 끝 알림을 받을 곳이 있을 때
        (run()의 메시지 루프, 또는 재생 도구가 _post_done을 바꿔 끼운 경우)."""
        if not self.cfg.get("overlay", {}).get("ocr_thread", True):
            return False
        return self.main_tid is not None or getattr(self._post_done, "__func__", None) is not App._post_done

    def _post_done(self):
        """(작업 스레드에서 부름) 메인 스레드 메시지 루프에 'OCR 끝남' 알림."""
        if self.main_tid is not None:
            user32.PostThreadMessageW(self.main_tid, WM_OCR_DONE, 0, 0)

    def timer_hz(self) -> int:
        return max(1, min(4, self.cfg.get("overlay", {}).get("hz", 3)))

    def stop_worker(self):
        if self.worker is not None:
            self.worker.close()
            self.worker = None
        if self.worker2 is not None:
            self.worker2.close()
            self.worker2 = None
        for o in (self.ocr, self.ocr2):
            try:
                if o is not None:
                    o.close()
            except Exception:
                pass

    def on_ocr_done(self):
        """(메인 스레드) 작업 스레드가 끝낸 OCR 결과를 받아 매칭·덮개 결정·그리기. 그사이 화면 초기화(매든 창 잃음·
        녹화용 모드 전환·복구·모드 바꿈)가 있었으면 버림."""
        if self.worker2 is not None:
            j2 = self.worker2.take()
            if j2 is not None:
                self._finish_second(j2)
        if self.worker is None:
            return None
        job = self.worker.take()
        if job is None:
            return None
        layer = None
        if job.err is not None:
            self.ocr_errors = getattr(self, "ocr_errors", 0) + 1
            n = self.ocr_errors
            self.full_small = None          # 못 읽은 화면이므로 주기 전체 다시 읽기를 건너뛰지 않음
            if n <= 3 or n % 50 == 0:
                print(f"[오류] OCR 작업: {job.err!r}" + (f"\n{job.tb.rstrip()}" if n <= 3 else f" ({n}번째)"), flush=True)
            if n >= 3:
                self.ocr_errors = 0
                self.recover(f"OCR 오류 연속 {n}번")
        elif job.reg == self.region and not self.paused and self.active and self.mode == "B":
            layer = self._finish_tick(job)       # 예외는 부른 쪽(메시지 루프)이 '갱신' 오류로 셈
            self.ocr_errors = 0
        if getattr(self, "tick_missed", False) and self.active and self.mode == "B":
            self.tick_missed = False
            self.tick_overlay()
        return layer

    def _finish_tick(self, job):
        img, reg, rects, why, now, t0, ratio = job.img, job.reg, job.rects, job.why, job.now, job.t0, job.ratio
        W, H = img.size
        full_rect = (0, 0, W, H)
        for r, lines in job.results:
            # 사각형과 조금이라도 겹치는 캐시 줄은 모두 버리고 새로 읽음(가운데만 보던 예전 방식은 걸친 줄이 남았음)
            self.lines = [ln for ln in self.lines if not _hits(ln.box, r)]
            self.lines += lines
        ocr_ms = job.ocr_ms
        res = self.matcher.match(self.lines, img.width, img.height)
        shown = self._add_second(res, img, job.small)
        new = self._store_unknown(res, img, now, job.small)
        plans = self.tracker.update(img, shown, self.cfg.get("font", "%WINDIR%/Fonts/malgunbd.ttf"),
                                    full=(rects == [full_rect]), now=now, ocr=bool(rects), rects=rects)
        self._after_track(W, H)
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

    def _after_track(self, W, H):
        """OV14: 덮개 결정 뒤 줄 캐시 정리(갱신 루프 구조와 무관하게, tracker.update 바로 다음에 부를 것).
        O8 화면 전환(tracker.scene_cut) → 줄 캐시를 비우고 다음 갱신에 전체를 다시 읽음.
        O1 묵은 캐시(tracker.stale_boxes) → 그 자리 캐시 줄을 버리고, 비교 기준 그림의 그 자리를 비워 다음 갱신에 다시 읽게 함."""
        tr = self.tracker
        if getattr(tr, "scene_cut", False):
            self.lines = []; self.prev_small = None; self.last_full = 0.0
            return
        boxes = getattr(tr, "stale_boxes", None)
        if not boxes:
            return
        rs = [(b[0], b[1], b[0] + b[2], b[1] + b[3]) for b in boxes]
        if self.second is not None:
            self.second.drop(rs)
        self.lines = [ln for ln in self.lines if not any(_hits(ln.box, r) for r in rs)]
        if self.prev_small is not None:
            s = max(1, int(self.cfg.get("overlay", {}).get("diff_scale", 4)))
            for r in rs:
                b = (max(0, int(r[0]) // s), max(0, int(r[1]) // s), min(self.prev_small.width, -(-int(r[2]) // s)),
                     min(self.prev_small.height, -(-int(r[3]) // s)))
                if b[2] > b[0] and b[3] > b[1]:      # 밝기를 반 바퀴 돌려 둠 → 그 자리는 반드시 '바뀜'
                    self.prev_small.paste(self.prev_small.crop(b).point(lambda v: (v + 128) & 255), b[:2])

    TRACE_WHY = {"전체": "full", "부분": "partial", "주기 전체": "periodic", "넓어서 전체": "wide", "고정 판정": "recheck",
                 "옮겨 읽기": "second",
                 "빠른 확인": "fast"}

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
        self._second_reset()
        self.trace.row(time.monotonic(), self.trace_tick, "MODE", reason=f"{mode}-{'on' if self.active else 'off'}")
        if mode == "B" and self.active:
            hz = max(1, min(4, self.cfg.get("overlay", {}).get("hz", 3)))
            self.timer = user32.SetTimer(None, 0, int(1000 / hz), None)
        print(f"[모드] {mode}", flush=True)

    # --- 실행
    def run_once(self):
        """--once: 창 없이 한 번 처리하고 결과 그림 저장."""
        os.makedirs(os.path.join(DATA, "out"), exist_ok=True)
        if self.mode == "A":
            img, res = self.scan_once()
            panel = render_panel(res.matches, len(res.unknowns), self.cfg)
            canvas = img.convert("RGBA")
            p = self.cfg.get("panel", {}); mg = p.get("margin", 40)
            canvas.alpha_composite(panel, (canvas.width - panel.width - mg, mg))
            out = os.path.join(DATA, "out", "live_A.png")
        else:
            layer = self.tick_overlay_nowin()
            canvas = self.grab().convert("RGBA"); canvas.alpha_composite(layer)
            out = os.path.join(DATA, "out", "live_B.png")
        from offline_render import mask_privacy   # 저장 그림에는 계정 ID 영역을 모자이크
        mask_privacy(canvas, self.cfg.get("privacy_zones", [])).resize((canvas.width // 2, canvas.height // 2)).save(out)
        print(f"[저장] {out}", flush=True)

    def tick_overlay_nowin(self):
        img = self.grab()
        lines = self.ocr.recognize(img, factor=self.factor)
        res = self.matcher.match(lines, img.width, img.height)
        shown = [m for m in res.matches if (m.ko or "").strip()]
        print(f"[B] 줄 {len(lines)} / 덮음 {len(shown)}", flush=True)
        return render_overlay_layer(img, shown, self.cfg.get("font", "%WINDIR%/Fonts/malgunbd.ttf"))

    def run(self):
        _register_class()
        self.panel = LayeredWindow("MaddenKo Panel")
        self.overlay = LayeredWindow("MaddenKo Overlay")
        print(f"[창] 캡처 제외 설정: 패널 0x{self.panel.affinity():X}, 오버레이 0x{self.overlay.affinity():X} "
              f"(0x11이면 WDA_EXCLUDEFROMCAPTURE)", flush=True)
        try:
            self.dwm = game_pids(("dwm.exe",))
        except Exception:
            self.dwm = set()
        if self.cfg.get("tray", True):
            try:
                self.tray = TrayIcon("매든 한글 오버레이", self._tray_items, self._tray_command)
            except Exception as e:
                self._report_error("트레이 아이콘", e)
                self.tray = None
        if self.record_cfg:
            self.set_record(True, "설정 record_mode")
        else:
            self._tray_tip()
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
                render_panel(res.matches, len(res.unknowns), self.cfg).save(os.path.join(DATA, "out", "live_panel.png"))
        msg = w.MSG()
        self.main_tid = ctypes.windll.kernel32.GetCurrentThreadId()     # OV14B: OCR 끝 알림(WM_OCR_DONE) 받을 곳
        try:
            while user32.GetMessageW(byref(msg), None, 0, 0) > 0:
                if msg.message == WM_OCR_DONE:
                    try:
                        self.on_ocr_done()
                        self.tick_errors = 0
                    except Exception as e:
                        self.tick_errors += 1
                        self._report_error("갱신", e)
                        if self.tick_errors >= 3:
                            self.recover(f"갱신 오류 연속 {self.tick_errors}번")
                    continue
                if msg.message == WM_HOTKEY:
                    try:
                        self.on_hotkey(msg.wParam)
                    except Exception as e:
                        self._report_error("단축키", e)
                elif msg.message == WM_TIMER:
                    if msg.wParam == self.timer and self.mode == "B" and self.active:
                        try:
                            self.tick_overlay()
                            if self.worker is None or not self.worker.busy:     # OCR을 맡겼으면 결과 처리 때 판정
                                self.tick_errors = 0
                        except Exception as e:  # 한 번 실패해도 계속(R1: traceback을 로그에 남기고, 연속 3번이면 복구)
                            self.tick_errors += 1
                            self._report_error("갱신", e)
                            if self.tick_errors >= 3:
                                self.recover(f"갱신 오류 연속 {self.tick_errors}번")
                    elif msg.wParam == housekeeping:
                        if any(q is not None and q.done is not None for q in (self.worker, self.worker2)):
                            # OV14B: 알림 메시지를 잃었을 때(트레이 메뉴 같은 모달 루프 중엔 스레드 메시지가 버려짐) 대비
                            try:
                                self.on_ocr_done()
                            except Exception as e:
                                self.tick_errors += 1
                                self._report_error("갱신", e)
                        self.trace.flush()
                        self.store.save(force=False)        # 1223: 묶어 둔 unknown 저장(save_sec마다, 실패해도 예외 없음)
                        try:
                            self.health_check()
                        except Exception as e:
                            self._report_error("점검", e)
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
            try:
                self.stop_worker()
            except Exception:
                pass
            self.main_tid = None
            for hid in self.HK.values():
                user32.UnregisterHotKey(None, hid)
            if self.tray is not None:
                self.tray.close()
            if self.wgc is not None:
                try:
                    self.wgc.close()
                except Exception:
                    pass
            self._flush_unknown()
            self.store.save()
            self.trace.row(time.monotonic(), self.trace_tick, "END")
            self.trace.close()
            if self.cap:
                self.cap.close()
            print("[끝]", flush=True)

    def _tray_items(self):
        return [(self.TRAY_RECORD, "녹화용 모드 (OBS에 한글 상자 보이기)", self.record),
                (self.TRAY_TOGGLE, "번역 켜기", self.active),
                None,
                (self.TRAY_QUIT, "끝내기", False)]

    def _tray_command(self, cmd: int):
        if cmd == self.TRAY_RECORD:
            self.set_record(not self.record, "트레이 메뉴")
        elif cmd == self.TRAY_TOGGLE:
            self.on_hotkey(self.HK["toggle"])
        elif cmd == self.TRAY_QUIT:
            print("[끝] 트레이 메뉴에서 끝내기", flush=True)
            user32.PostQuitMessage(0)

    def on_hotkey(self, hid):
        if hid == self.HK["quit"]:
            user32.PostQuitMessage(0)
        elif hid == self.HK["toggle"]:
            self.active = not self.active
            print(f"[켜기/끄기] {'켬' if self.active else '끔'}", flush=True)
            if not self.active:
                self.panel.hide(); self.overlay.hide()
            self.set_mode(self.mode)
            self._tray_tip()
        elif hid == self.HK["record"]:
            self.set_record(not self.record, "단축키")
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


# ---------------------------------------------------------------- 알림·상태 파일(배포판)
STATUS_PATH = os.path.join(DATA, "ocr_status.json")
NOTICE_EVERY_SEC = 24 * 3600          # 같은 안내 창은 하루에 한 번만(게임을 켤 때마다 뜨면 귀찮음). 기록(overlay.log)에는 매번 남김


def _write_ocr_status(d: dict, keep_notified: bool = True):
    """DATA\\ocr_status.json: 마지막 OCR 상태(실행기·설치기가 읽을 수 있음). 쓰기 실패는 무시."""
    try:
        old = {}
        if keep_notified and os.path.isfile(STATUS_PATH):
            with open(STATUS_PATH, encoding="utf-8") as f:
                old = json.load(f)
        d = dict(d)
        d["time"] = time.strftime("%Y-%m-%d %H:%M:%S")
        d["version"] = VERSION
        if "notified_at" in old and "notified_at" not in d:
            d["notified_at"] = old["notified_at"]
        os.makedirs(DATA, exist_ok=True)
        with open(STATUS_PATH, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False, indent=1)
    except Exception:
        pass


def _message_box(title: str, text: str, icon: int = 0x30):
    """메시지 창(별도 스레드: 창이 열려 있어도 오버레이는 계속 돎). 0x30 = 경고, 0x10 = 오류. 맨 위(TOPMOST)."""
    def run():
        try:
            user32.MessageBoxW(None, text, title, icon | 0x40000)
        except Exception:
            pass
    threading.Thread(target=run, daemon=True, name="msgbox").start()


def _ocr_missing_notice(msg: str, engine: str):
    """영어 OCR 없음: 기록 + 상태 파일 + (하루 한 번) 알림 창. 오버레이는 대체 엔진으로 계속 동작."""
    print("[주의] " + msg.replace("\n", "\n   "), flush=True)
    old = {}
    try:
        with open(STATUS_PATH, encoding="utf-8") as f:
            old = json.load(f)
    except Exception:
        pass
    now = time.time()
    notify = now - float(old.get("notified_at", 0) or 0) > NOTICE_EVERY_SEC
    d = {"status": "no_english", "engine": engine}
    if notify:
        d["notified_at"] = now
    _write_ocr_status(d)
    if notify:
        _message_box("매든 한글 오버레이 - 영어 문자 인식 없음", msg)


CHECK_EXIT = {"ok": 0, "no_english": 10, "none": 11, "error": 12}


def run_check_ocr(out_path: str | None) -> int:
    """--check-ocr: Windows 영어 문자 인식(OCR) 확인. 종료 코드 0 = 영어 OCR 있음, 10 = 없음(다른 언어 엔진만 있어 대체 가능, 정확도 낮음),
    11 = OCR 엔진이 하나도 없음, 12 = Windows OCR 자체를 못 부름. 결과는 JSON으로 표준 출력(있을 때)과 --check-out 파일에 씀."""
    r = check_ocr()
    r["exit_code"] = CHECK_EXIT.get(r["status"], 12)
    r["howto"] = "" if r["status"] == "ok" else __import__("ocr_core").EN_HOWTO
    txt = json.dumps(r, ensure_ascii=False, indent=1)
    if out_path:
        try:
            os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
            with open(out_path, "w", encoding="utf-8") as f:
                f.write(txt)
        except OSError:
            pass
    if sys.stdout is not None:
        try:
            sys.stdout.reconfigure(encoding="utf-8")
            print(txt, flush=True)
        except Exception:
            pass
    return r["exit_code"]


_MUTEX = None


def single_instance() -> bool:
    """오버레이가 이미 떠 있으면 False(중복 실행 방지, 이름 있는 뮤텍스)."""
    global _MUTEX
    kernel32.CreateMutexW.restype = c_void_p
    kernel32.CreateMutexW.argtypes = [c_void_p, w.BOOL, w.LPCWSTR]
    _MUTEX = kernel32.CreateMutexW(None, False, "Local\\MaddenKR_Overlay_Singleton")
    return ctypes.get_last_error() != 183          # ERROR_ALREADY_EXISTS


def main():
    ap = argparse.ArgumentParser(description="매든 서버 문구 화면 번역(실시간 뼈대)")
    ap.add_argument("--config", default=os.path.join(HERE, "overlay_config.json"))
    ap.add_argument("--version", action="version", version=f"한글 오버레이 {VERSION}")
    ap.add_argument("--check-ocr", action="store_true",
                    help="Windows 영어 OCR 확인만 하고 끝냄(종료 코드 0 있음 / 10 영어 없음 / 11 엔진 없음 / 12 오류)")
    ap.add_argument("--check-out", help="--check-ocr 결과(JSON)를 쓸 파일")
    ap.add_argument("--mode", choices=["A", "B", "a", "b"])
    ap.add_argument("--source", help="화면 대신 쓸 이미지 파일(시험용)")
    ap.add_argument("--once", action="store_true", help="한 번 처리하고 out/live_<모드>.png 저장 후 종료")
    ap.add_argument("--scan-on-start", action="store_true")
    ap.add_argument("--save-panel", action="store_true", help="--scan-on-start 때 패널 그림을 out/live_panel.png로 저장")
    ap.add_argument("--duration", type=float, default=0)
    ap.add_argument("--wait-game", action="store_true", help="매든이 켜질 때까지 기다렸다 시작하고, 매든이 꺼지면 같이 끝남")
    ap.add_argument("--wait-timeout", type=float, default=600, help="--wait-game: 매든을 기다리는 최대 초")
    ap.add_argument("--wait-settle", type=float, default=30, help="--wait-game: 매든 실행 확인 뒤 시작까지 기다리는 초")
    args = ap.parse_args()
    if args.check_ocr:
        sys.exit(run_check_ocr(args.check_out))
    if sys.stdout is not None:
        sys.stdout.reconfigure(encoding="utf-8")
    try:                                    # R1: 출력·오류를 work\overlay.log에도 남김
        lp = setup_logging(load_app_config(args.config))
    except Exception as e:
        lp = None
        print(f"[로그] 설정을 읽지 못해 로그 파일 없이 진행: {e}", flush=True)
    if lp:
        print(f"[로그] === 오버레이 시작 pid {os.getpid()} / 인자 {' '.join(sys.argv[1:]) or '(없음)'} / 로그 {lp}", flush=True)
    if not args.once and not args.source and not single_instance():
        print("[끝] 오버레이가 이미 실행 중이라 이 실행은 끝냅니다.", flush=True)
        sys.exit(3)
    if args.wait_game and not args.source and not wait_for_game(args.wait_timeout, args.wait_settle):
        return
    try:
        app = App(args)
        if args.once:
            app.run_once()
        else:
            app.run()
    except SystemExit:
        raise
    except OcrUnavailable as e:
        print(f"[오류] {e}", flush=True)
        _write_ocr_status({"status": "none", "engine": ""})
        if FROZEN:
            user32.MessageBoxW(None, str(e), "매든 한글 오버레이 - 시작할 수 없음", 0x10 | 0x40000)
        sys.exit(2)
    except BaseException:
        print("[치명] 오버레이가 예외로 끝납니다:\n" + traceback.format_exc().rstrip(), flush=True)
        if FROZEN:
            user32.MessageBoxW(None, f"오버레이가 예기치 않게 멈췄습니다.\n기록 파일을 확인하세요:\n{os.path.join(DATA, 'overlay.log')}",
                               "매든 한글 오버레이", 0x10 | 0x40000)
        raise


if __name__ == "__main__":
    main()
