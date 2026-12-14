"""Windows.Media.Ocr 감싸기(오프라인 시제품·실시간 프로그램 공용).

- 엔진 선택: 설정의 ocr_lang 순서대로 시도합니다. 기본값 ["en-US", "en", "*"]이라
  영어(en-US) OCR 엔진이 설치되면 자동으로 그것을 쓰고, 없으면 사용자 프로필 언어(지금은 ko)로 돌아갑니다.
- 입력 이미지는 ocr_width(기본 2560) 폭으로 줄여서 읽습니다. 5120 원본보다 2560이 더 잘 읽혔습니다
  (qa/SERVER_TEXT_OPTIONS.md 3.1: 정확 86% 대 69%).
- 결과 좌표는 원본 이미지(화면) 픽셀 기준으로 되돌려 줍니다.
- 보조 엔진(설정 ocr_secondary, 기본 ["ko"]): 주 엔진(en-US)과 다른 언어 엔진이 설치돼 있으면 한 번 더 읽어 합칩니다.
  * 주 엔진 줄과 겹치지 않는 보조 엔진 줄만 더합니다(en 엔진이 한글 섞인 줄을 통째로 버리는 경우 보충:
    예) '슈퍼스타 패스 STORE SKILLS' 탭 줄).
  * 보조 엔진이 읽은 한글 낱말 위치는 '이미 한글인 곳'으로 표시해, 주 엔진이 한글을 영어 잡음으로 잘못 읽어도
    덮지 않게 합니다(matcher가 Line.src / Word.hangul을 봄).
  * en 엔진이 없으면 ko 엔진 하나만 씁니다(예전 경로 그대로).
- 배포판(0.1.0): 영어 엔진이 없으면 live.py/offline_render.py가 english_missing_message()로 설치 방법을 한국어로 알리고,
  엔진을 하나도 못 만들면 OcrUnavailable(한국어 안내)을 냅니다.
"""
from __future__ import annotations

import asyncio
import re
import time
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


def available_languages() -> list[str]:
    return [l.language_tag for l in OcrEngine.available_recognizer_languages]


def is_english(tag: str) -> bool:
    return (tag or "").lower().split("-")[0] == "en"


_EN_HOWTO = (
    "  설치 방법(한 번만, 인터넷 필요):\n"
    "   1) Windows 설정 → 시간 및 언어 → 언어 및 지역 → [언어 추가] → 'English (United States)' 설치\n"
    "      (표시 언어는 바꾸지 않아도 됩니다. 한국어를 그대로 맨 위에 두세요.)\n"
    "   2) 또는 관리자 PowerShell에서:\n"
    "      Add-WindowsCapability -Online -Name \"Language.OCR~~~en-US~0.0.1.0\"\n"
    "   설치 후 오버레이를 다시 켜면 시작 줄에 'OCR en-US'가 보입니다.")


def english_missing_message(current: str) -> str:
    """영어 OCR이 없어 다른 언어 엔진으로 돌아갔을 때 보여 줄 안내(한국어)."""
    return ("\n[주의] Windows 영어(English) 문자 인식(OCR)이 설치돼 있지 않습니다.\n"
            f"  지금은 '{current}' 엔진으로 대신 읽고 있어 영어를 덜 정확하게 읽고, 한글로 바뀌는 문구가 줄어듭니다.\n"
            + _EN_HOWTO + "\n")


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
        if eng is not None:
            return eng, eng.recognizer_language.language_tag
    raise OcrUnavailable(f"Windows 문자 인식(OCR) 엔진을 만들 수 없습니다. 설치된 OCR 언어: {avail or '없음'}\n" + _EN_HOWTO)


def _to_bitmap(img: Image.Image) -> SoftwareBitmap:
    img = img.convert("RGBA")
    data = img.tobytes("raw", "BGRA")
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
    def __init__(self, prefs=("en-US", "en", "*"), ocr_width: int = 2560, secondary=("ko",)):
        self.engine, self.lang = create_engine(prefs)
        self.ocr_width = ocr_width
        self.last_ms = 0
        self._loop = asyncio.new_event_loop()
        self.engine2, self.lang2 = None, ""
        avail = available_languages()
        for tag in secondary or ():
            m = [a for a in avail if (a.lower() == tag.lower() or a.lower().startswith(tag.lower() + "-"))]
            if m and m[0].lower() != self.lang.lower():
                self.engine2 = OcrEngine.try_create_from_language(Language(m[0]))
                self.lang2 = m[0]
                break

    @property
    def label(self) -> str:
        return self.lang + (f"+{self.lang2}" if self.engine2 else "")

    def recognize(self, img: Image.Image, offset=(0, 0), factor: float | None = None) -> list[Line]:
        """주 엔진 + (있으면) 보조 엔진 결과를 합친 줄 목록. 좌표는 img 원래 크기 기준 + offset."""
        t = time.perf_counter()
        bmp, scale = self._prep(img, factor)
        prim = self._run(self.engine, bmp, scale, offset, self.lang)
        if self.engine2 is not None:
            sec = self._run(self.engine2, bmp, scale, offset, self.lang2)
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
        if scale > 1.0:
            img = img.resize((max(1, round(img.width / scale)), max(1, round(img.height / scale))), Image.LANCZOS)
        if max(img.size) > OcrEngine.max_image_dimension:
            raise ValueError(f"이미지가 너무 큽니다: {img.size}")
        return _to_bitmap(img), scale

    def _run(self, engine, bmp, scale, offset, tag) -> list[Line]:
        res = self._loop.run_until_complete(engine.recognize_async(bmp))
        ox, oy = offset
        out = []
        for ln in res.lines:
            ws = []
            for w in ln.words:
                r = w.bounding_rect
                ws.append(Word(w.text, r.x * scale + ox, r.y * scale + oy, r.width * scale, r.height * scale))
            if ws:
                out.append(Line(ln.text, ws, tag))
        return out
