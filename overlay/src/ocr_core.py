"""Windows.Media.Ocr 감싸기(오프라인 시제품·실시간 프로그램 공용).

- 엔진 선택: 설정의 ocr_lang 순서대로 시도합니다. 기본값 ["en-US", "en", "*"]이라
  영어(en-US) OCR 엔진이 설치되면 자동으로 그것을 쓰고, 없으면 사용자 프로필 언어(지금은 ko)로 돌아갑니다.
- 입력 이미지는 ocr_width(기본 2560) 폭으로 줄여서 읽습니다. 5120 원본보다 2560이 더 잘 읽혔습니다
  (개발 중 비교: 정확 86% 대 69%).
- 결과 좌표는 원본 이미지(화면) 픽셀 기준으로 되돌려 줍니다.
- 보조 엔진(설정 ocr_secondary, 기본 ["ko"]): 주 엔진(en-US)과 다른 언어 엔진이 설치돼 있으면 한 번 더 읽어 합칩니다.
  * 주 엔진 줄과 겹치지 않는 보조 엔진 줄만 더합니다(en 엔진이 한글 섞인 줄을 통째로 버리는 경우 보충:
    예) '슈퍼스타 패스 STORE SKILLS' 탭 줄).
  * 보조 엔진이 읽은 한글 낱말 위치는 '이미 한글인 곳'으로 표시해, 주 엔진이 한글을 영어 잡음으로 잘못 읽어도
    덮지 않게 합니다(matcher가 Line.src / Word.hangul을 봄).
  * en 엔진이 없으면 ko 엔진 하나만 씁니다(예전 경로 그대로).
- OV14(2026-12-18) 성능·스레드
  * 보조 엔진을 주 엔진과 동시에 돌림(parallel=True, 기본): 두 엔진 시간의 합 → 긴 쪽 하나. 결과 합치는 방식은 같음.
  * 스레드마다 자기 asyncio 루프를 씀(실시간 프로그램이 OCR을 별도 스레드에서 부름). recognize는 잠금으로 한 번에 하나.
- OV14B(2026-12-18) 회색조 입력(gray=True, 설정 ocr_gray, 기본 켬): 줄이기 전에 회색조(L)로 바꿈.
  * 줄이기(LANCZOS) 비용 약 73ms → 약 34ms(5120x2160 → 2560x1080).
  * 녹화 96장 비교(색 그대로 대비): 매칭 390개 중 빠짐 5·늘어남 18. 늘어난 것은 실제 화면에 있는 경기 중 배너
    (Stiff Arm!·Broken Tackle·First Down!·Good Route Running 등)·플레이콜 열 → 빨강 바탕 흰 글자를 더 잘 읽음.
    빠진 것은 같은 문구가 다른 줄 묶음으로 잡힌 것 2, 플레이콜 숫자 줄 3('7회 사용 | 평균 9.6야드'). ocr_gray=false면 예전 그대로.
- OV16(2026-12-19) 기울기 보정: Windows OCR이 화면 사선 때문에 text_angle ≠ 0을 내면 낱말 좌표가 '돌린 그림' 기준으로
  옵니다. 비트맵 중심 기준으로 각도만큼 되돌려(deskew_rect) 화면 좌표로 씁니다. 녹화 1초 표본의 약 8%에서 발생,
  어긋남 최대 314px → 보정 뒤 0~1px(개발용 시험).
"""
from __future__ import annotations

import asyncio
import math
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

from PIL import Image
from winrt.windows.globalization import Language
from winrt.windows.graphics.imaging import BitmapAlphaMode, BitmapPixelFormat, SoftwareBitmap
from winrt.windows.media.ocr import OcrEngine
from winrt.windows.storage.streams import DataWriter


@dataclass
class Word:
    text: str
    x: float
    y: float
    w: float
    h: float
    hangul: bool = False      # 보조(ko) 엔진 기준으로 한글 자리에 있는 낱말


@dataclass
class Line:
    text: str
    words: list[Word] = field(default_factory=list)
    src: str = ""             # 읽은 엔진 언어 태그

    @property
    def box(self) -> tuple[float, float, float, float]:
        x0 = min(w.x for w in self.words); y0 = min(w.y for w in self.words)
        x1 = max(w.x + w.w for w in self.words); y1 = max(w.y + w.h for w in self.words)
        return x0, y0, x1 - x0, y1 - y0


class OcrUnavailable(RuntimeError):
    """Windows OCR 엔진을 하나도 만들 수 없음(메시지는 사용자에게 그대로 보여 줄 한국어)."""


def _fake_langs():
    """시험용: 환경 변수 MADDENKR_FAKE_OCR_LANGS(예: 'ko' 또는 'zz')가 있으면 설치된 OCR 언어를 그 목록으로 가장함
    (영어 OCR이 없는 PC의 동작을 이 PC에서 확인하는 용도). 평소에는 없음."""
    v = os.environ.get("MADDENKR_FAKE_OCR_LANGS")
    return None if v is None else [x.strip().lower() for x in v.split(",") if x.strip()]


def available_languages() -> list[str]:
    real = [l.language_tag for l in OcrEngine.available_recognizer_languages]
    fake = _fake_langs()
    return real if fake is None else [r for r in real if r.lower() in fake]


def is_english(tag: str) -> bool:
    return (tag or "").lower().split("-")[0] == "en"


EN_HOWTO = (
    "설치 방법(한 번만, 인터넷 필요):\n"
    " 1) Windows 설정 → 시간 및 언어 → 언어 및 지역 → [언어 추가] → 'English (United States)' 설치\n"
    "    (표시 언어는 바꾸지 않아도 됩니다. 한국어를 그대로 맨 위에 두세요.)\n"
    " 2) 또는 관리자 PowerShell에서:\n"
    "    Add-WindowsCapability -Online -Name \"Language.OCR~~~en-US~0.0.1.0\"\n"
    "설치 후 오버레이를 다시 켜면 됩니다.")


def english_missing_message(current: str) -> str:
    """영어 OCR이 없어 다른 언어 엔진으로 돌아갔을 때 보여 줄 안내(한국어)."""
    return ("Windows 영어(English) 문자 인식(OCR)이 설치돼 있지 않습니다.\n"
            f"지금은 '{current}' 엔진으로 대신 읽고 있어 영어를 덜 정확하게 읽고, 한글로 바뀌는 문구가 크게 줄어듭니다.\n"
            + EN_HOWTO)


def check_ocr(prefs=("en-US", "en", "*")) -> dict:
    """설치기·실행기용 점검. 결과 dict: status(ok / no_english / none / error), english(bool), languages(설치된 OCR 언어),
    engine(실제로 쓸 엔진 태그), message(한국어). status별 종료 코드는 live.py --check-ocr 참고."""
    try:
        avail = available_languages()
    except Exception as e:                      # winrt 자체가 안 뜸
        return {"status": "error", "english": False, "languages": [], "engine": "", "message": f"Windows 문자 인식을 쓸 수 없습니다: {e!r}"}
    en = [a for a in avail if is_english(a)]
    if en:
        return {"status": "ok", "english": True, "languages": avail, "engine": en[0], "message": ""}
    try:
        eng, tag = create_engine(prefs)
    except OcrUnavailable as e:
        return {"status": "none", "english": False, "languages": avail, "engine": "", "message": str(e)}
    return {"status": "no_english", "english": False, "languages": avail, "engine": tag, "message": english_missing_message(tag)}


def create_engine(prefs=("en-US", "en", "*")):
    """선호 순서대로 엔진을 만듭니다. '*'는 사용자 프로필 언어입니다. (엔진, 언어 태그)를 돌려줍니다."""
    avail = available_languages()
    for tag in prefs:
        if tag == "*":
            eng = OcrEngine.try_create_from_user_profile_languages()
        else:
            # 'en'처럼 짧게 적으면 설치된 en-* 엔진 중 첫 번째를 씁니다.
            match = [a for a in avail if a.lower() == tag.lower() or a.lower().startswith(tag.lower() + "-")]
            if not match:
                continue
            eng = OcrEngine.try_create_from_language(Language(match[0]))
        if eng is not None and tag == "*" and _fake_langs() is not None and \
                eng.recognizer_language.language_tag.lower() not in _fake_langs():
            eng = None
        if eng is not None:
            return eng, eng.recognizer_language.language_tag
    raise OcrUnavailable(f"Windows 문자 인식(OCR) 엔진을 만들 수 없습니다. 설치된 OCR 언어: {avail or '없음'}\n" + EN_HOWTO)


def _to_bitmap(img: Image.Image) -> SoftwareBitmap:
    if img.mode == "L":       # 회색조: B=G=R=L, A=255 (convert("RGBA")+BGRA 순서와 같은 값)
        data = Image.merge("RGBA", (img, img, img, Image.new("L", img.size, 255))).tobytes()
    else:
        data = img.convert("RGBA").tobytes("raw", "BGRA")
    dw = DataWriter()
    dw.write_bytes(data)
    return SoftwareBitmap.create_copy_from_buffer(
        dw.detach_buffer(), BitmapPixelFormat.BGRA8, img.width, img.height, BitmapAlphaMode.PREMULTIPLIED)


HANGUL_CH = re.compile(r"[가-힣ㄱ-ㆎ]")


def _mostly_hangul(t: str) -> bool:
    return len(HANGUL_CH.findall(t)) > len(re.findall(r"[A-Za-z0-9]", t))


def _overlap(a, b) -> float:
    """두 박스 겹친 넓이 / 작은 쪽 넓이."""
    x0 = max(a[0], b[0]); y0 = max(a[1], b[1])
    x1 = min(a[0] + a[2], b[0] + b[2]); y1 = min(a[1] + a[3], b[1] + b[3])
    if x1 <= x0 or y1 <= y0:
        return 0.0
    return (x1 - x0) * (y1 - y0) / max(1.0, min(a[2] * a[3], b[2] * b[3]))


class Ocr:
    def __init__(self, prefs=("en-US", "en", "*"), ocr_width: int = 2560, secondary=("ko",), parallel: bool = True,
                 gray: bool = False):
        self._args = (prefs, ocr_width, secondary, parallel, gray)
        self.engine, self.lang = create_engine(prefs)
        self.ocr_width = ocr_width
        self.gray = gray
        self.last_ms = 0
        self.last_angle = 0.0                 # OV16: 주 엔진이 마지막으로 낸 text_angle(도)
        self._tl = threading.local()          # 스레드마다 asyncio 루프(OV14)
        self._lock = threading.Lock()
        self.parallel = parallel
        self._pool = None
        self.engine2, self.lang2 = None, ""
        avail = available_languages()
        for tag in secondary or ():
            m = [a for a in avail if (a.lower() == tag.lower() or a.lower().startswith(tag.lower() + "-"))]
            if m and m[0].lower() != self.lang.lower():
                self.engine2 = OcrEngine.try_create_from_language(Language(m[0]))
                self.lang2 = m[0]
                break

    def _loop_here(self):
        lp = getattr(self._tl, "loop", None)
        if lp is None:
            lp = self._tl.loop = asyncio.new_event_loop()
        return lp

    @property
    def _loop(self):          # 예전 이름(다른 도구가 쓸 수 있음)
        return self._loop_here()

    def clone(self) -> "Ocr":
        """같은 설정의 새 엔진(옮겨 읽기용: 다른 스레드에서 첫 읽기와 서로 기다리지 않게)."""
        return Ocr(*self._args)

    def close(self):
        if self._pool is not None:
            self._pool.shutdown(wait=False, cancel_futures=True)
            self._pool = None

    @property
    def label(self) -> str:
        return self.lang + (f"+{self.lang2}" if self.engine2 else "")

    def recognize(self, img: Image.Image, offset=(0, 0), factor: float | None = None) -> list[Line]:
        """주 엔진 + (있으면) 보조 엔진 결과를 합친 줄 목록. 좌표는 img 원래 크기 기준 + offset."""
        with self._lock:
            return self._recognize(img, offset, factor)

    def _recognize(self, img, offset, factor):
        t = time.perf_counter()
        bmp, scale = self._prep(img, factor)
        fut = None
        if self.engine2 is not None and self.parallel:
            if self._pool is None:
                self._pool = ThreadPoolExecutor(1, thread_name_prefix="ocr-ko")
            fut = self._pool.submit(self._run, self.engine2, bmp, scale, offset, self.lang2)
        prim = self._run(self.engine, bmp, scale, offset, self.lang)
        if self.engine2 is not None:
            sec = fut.result() if fut is not None else self._run(self.engine2, bmp, scale, offset, self.lang2)
            # 한글이 절반 넘는 낱말만 '한글 자리'로 봄(ko 엔진은 장식 영문을 'CHARA이ER'처럼 섞어 읽기도 함)
            hboxes = [(w.x, w.y, w.w, w.h) for ln in sec for w in ln.words if _mostly_hangul(w.text)]
            for ln in prim:                       # 한글 자리에 있는 주 엔진 낱말 표시
                for w in ln.words:
                    if any(_overlap((w.x, w.y, w.w, w.h), hb) > 0.5 for hb in hboxes):
                        w.hangul = True
            pboxes = [ln.box for ln in prim]
            for ln in sec:                        # 주 엔진이 못 읽은 자리의 줄만 보충
                if not any(_overlap(ln.box, pb) > 0.3 for pb in pboxes):
                    prim.append(ln)
                else:                             # 겹쳐도 한글 낱말 정보는 남김(덮기 금지 표시용)
                    hw = [w for w in ln.words if _mostly_hangul(w.text)]
                    if hw:
                        prim.append(Line(" ".join(w.text for w in hw), hw, self.lang2 + "-hangul"))
        self.last_ms = int((time.perf_counter() - t) * 1000)
        return prim

    def _prep(self, img, factor):
        """factor: 줄이는 배율을 직접 지정(화면 일부 조각을 전체 화면과 같은 배율로 읽을 때). 없으면 ocr_width 폭으로 맞춤."""
        scale = 1.0
        if factor is not None and factor < 1.0:
            scale = 1.0 / factor
        elif factor is None and self.ocr_width and img.width > self.ocr_width:
            scale = img.width / self.ocr_width
        if self.gray and img.mode != "L":
            img = img.convert("L")
        if scale > 1.0:
            img = img.resize((max(1, round(img.width / scale)), max(1, round(img.height / scale))), Image.LANCZOS)
        if max(img.size) > OcrEngine.max_image_dimension:
            raise ValueError(f"이미지가 너무 큽니다: {img.size}")
        return _to_bitmap(img), scale

    def _run(self, engine, bmp, scale, offset, tag) -> list[Line]:
        res = self._loop_here().run_until_complete(engine.recognize_async(bmp))
        ox, oy = offset
        ang = text_angle_of(res)
        if tag == self.lang:
            self.last_angle = ang
        W, H = bmp.pixel_width, bmp.pixel_height
        out = []
        for ln in res.lines:
            ws = []
            for w in ln.words:
                r = w.bounding_rect
                x, y, ww, hh = deskew_rect(r.x, r.y, r.width, r.height, ang, W, H)
                ws.append(Word(w.text, x * scale + ox, y * scale + oy, ww * scale, hh * scale))
            if ws:
                out.append(Line(ln.text, ws, tag))
        return out


ANGLE_EPS = 0.05          # 도. Windows OCR은 0.1° 단위로 냄


def text_angle_of(res) -> float:
    """OcrResult.text_angle(IReference<double> 또는 None)을 float로."""
    a = getattr(res, "text_angle", None)
    if a is None:
        return 0.0
    a = getattr(a, "value", a)
    try:
        return float(a or 0.0)
    except (TypeError, ValueError):
        return 0.0


def deskew_rect(x: float, y: float, w: float, h: float, angle: float, bw: float, bh: float):
    """OV16 A1: OCR 기울기 보정.

    Windows OCR은 화면에 사선(경기장 줄·흰 바닥 경계 등)이 있으면 글이 기울었다고 보고 text_angle(도)을 내며,
    이때 낱말 좌표를 '그림을 그 각도만큼 똑바로 돌린 좌표계'로 돌려줍니다. 회전 중심은 OCR에 넣은 비트맵의
    중심(bw/2, bh/2)입니다(전체 화면·부분 조각 모두 확인, 실제 경기 녹화의 에이전트 장면에서 오차 0~1px).
    낱말 중심을 그 각도만큼 되돌리고, 기울어진 글을 감싼 상자(가로·세로가 부푼 상자)에서 원래 가로·세로를 풉니다.
    입력·출력 좌표는 비트맵 픽셀 기준(배율·offset 적용 전)."""
    if abs(angle) < ANGLE_EPS:
        return x, y, w, h
    th = math.radians(angle)
    c, s = math.cos(th), math.sin(th)
    cx, cy = bw / 2.0, bh / 2.0
    px, py = x + w / 2.0 - cx, y + h / 2.0 - cy
    rx = px * c - py * s + cx
    ry = px * s + py * c + cy
    # 감싼 상자 W = w·c + h·|s|, H = w·|s| + h·c 를 w, h에 대해 풂(각도가 크거나 값이 이상하면 보고된 크기 유지)
    sa, ca = abs(s), abs(c)
    det = ca * ca - sa * sa
    nw, nh = w, h
    if det > 0.3:
        tw = (w * ca - h * sa) / det
        th_ = (h * ca - w * sa) / det
        if tw >= 0.6 * w:
            nw = tw
        if th_ >= 0.45 * h:
            nh = th_
        elif th_ > 0:          # 긴 줄: 세로 대부분이 기울기 탓 → 지나치게 줄지 않게 아래 한계
            nh = 0.45 * h
    return rx - nw / 2.0, ry - nh / 2.0, nw, nh
