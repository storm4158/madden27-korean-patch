"""OCR 줄 → 서버 문구 사전 매칭 엔진.

입력: ocr_core.Line 목록(단어 박스 포함, 화면 픽셀 좌표)과 화면 크기.
출력: 덮을 항목(Match) 목록과 사전에 없는 영어 덩어리(UnknownBlock) 목록.

규칙 요약
- 후보 만들기: OCR 한 줄 전체, 앞뒤 잡음(버튼 그림·체크 상자·숫자·한글)을 뗀 줄, 줄 안의 짧은 단어 구간(1~4단어),
  위아래로 이어지는 여러 줄(문단, 2~8줄).
- 비교 키: 소문자 → OCR 혼동 문자 정리(0→o, 1/l/|→i, 5→s, 6→g, 8→b) → 영문·숫자만 남기고 공백 제거.
  OCR이 단어를 붙이거나(MaxOut) 한글을 끼워 넣는(CHARA이ER) 경우를 흡수합니다(한글 한 글자는 '~' 한 칸).
- 퍼지 기준(사전 키 길이 L): L≤4 완전 일치, 5~6 ≥0.90, 7~8 ≥0.85, 9~16 ≥0.80, 17 이상 ≥0.78.
- 틀(template): {n} 숫자, {team} 팀 이름(영어 그대로), {name} 사람 이름, {code} 포지션 순번(HB1),
  {btn} 버튼 그림(번역에 안 씀), {v} 나머지 그대로. 정규식(혼동 문자 허용) → 실패하면 숫자만 '#'로 바꾼 퍼지 비교.
- 긴 문구 우선: 사전 키가 긴 항목부터 단어를 차지합니다. RISING STAR 안의 STAR는 먼저 RISING STAR가 가져갑니다.
- 짧은 낱말 오탐 방지(사전 키 10자 미만):
  * 대문자 항목(STAR 등)은 OCR 글자도 70% 이상 대문자여야 함
  * 줄 일부만 맞은 경우, 바로 옆 단어가 영어 낱말이면 간격이 글자 높이의 1.2배 이상이어야 함(탭 이름처럼 떨어진 라벨만 인정)
  * 키 4자 이하는 완전 일치만
- 비고에 [한줄]이 있는 항목은 한 줄 후보로만 맞춥니다(두 줄로 쌓인 로고 방지).
- 비고에 [대문자]: OCR 글자도 70% 이상 대문자일 때만. [정확]: 틀을 정규식으로만 맞춤(숫자 퍼지 비교 안 함).
- 로고·배경 글자: 글자 높이가 화면 높이의 max_line_height(기본 5.5%)보다 큰 줄은 매칭·수집하지 않습니다.
- 개인 정보: 설정 privacy_zones(계정 ID 표시 영역) 안의 줄과 '영문+숫자 섞인 한 낱말'(게이머 태그 모양)은 매칭·수집하지 않습니다.
- unknown: 매칭되지 않은 영어 줄을 문단 단위로 묶어 unknown.tsv에 쌓습니다(같은 키는 합치고 횟수만 올림).
- 문장 속 낱말 덮기 금지(OV5 2026-12-10): 덮는 낱말이 3개 이하인 매칭은 '문장 흐름'의 앞뒤 경계에 있어야 합니다.
  * 문장 흐름: 한 줄(큰 가로 틈으로 나눈 묶음)과, 문장이 이어지는 다음 줄(앞 줄이 . ! ? : 로 안 끝나고
    다음 줄이 소문자로 시작하거나, 앞 줄이 쉼표·연결어(the, of, and …)로 끝나거나, 둘 다 대문자 줄이고 앞 줄이 4낱말 이상).
  * 경계: 흐름의 처음/끝, 문장 부호(. ! ? : ;)로 끝난 낱말 다음, 글자 높이 1.2배 이상 가로 틈.
  * 경계가 아닌 자리의 짧은 매칭(예: 'balance, decisive acceleration, and enough'의 'acceleration')은 그리지 않고,
    그 줄은 unknown 문단에 통째로 들어갑니다(사전 담당이 문장 전체를 추가할 수 있게).
  * 매칭된 줄에 남은 영어 낱말이 4개 이상 이어지면 그 부분도 unknown으로 기록합니다.
- 퍼지 보조 규칙(OV6 2026-12-14):
  * 정도·방향 낱말(Slightly/Moderately/Significantly, more/less, increased/decreased/reduced/improved …)이
    양쪽에 다 있는데 다르면 퍼지로 맞추지 않음(뜻이 반대·다른 문장에 붙는 것 방지).
  * 느낌표 알림: 줄 전체·대문자·양쪽 '!'로 끝남·비율 0.84 이상이면 낱말 짝 1개까지 예외('ST FF ARM!' → STIFF ARM!).
  * 같은 항목의 짧은 후보가 문장 속 낱말로 막히면, 그 낱말을 모두 감싸는 같은 항목의 더 긴 후보(막히지 않은 것)를 대신 씀.
"""
from __future__ import annotations

import csv
import difflib
import hashlib
import os
import re
import time
import unicodedata
from dataclasses import dataclass, field

TEAMS = ["Cardinals", "Falcons", "Ravens", "Bills", "Panthers", "Bears", "Bengals", "Browns", "Cowboys",
         "Broncos", "Lions", "Packers", "Texans", "Colts", "Jaguars", "Chiefs", "Raiders", "Chargers", "Rams",
         "Dolphins", "Vikings", "Patriots", "Saints", "Giants", "Jets", "Eagles", "Steelers", "49ers",
         "Seahawks", "Buccaneers", "Titans", "Commanders"]

HANGUL = re.compile(r"[가-힣ㄱ-ㆎ]")
LATIN = re.compile(r"[A-Za-z]")
CONF = str.maketrans({"0": "o", "1": "i", "l": "i", "|": "i", "!": "i", "5": "s", "6": "g", "8": "b",
                      "Ⅰ": "i", "’": "'", "`": "'"})
SLOT_RE = re.compile(r"\{(\w+)\}")


def light(s: str) -> str:
    s = unicodedata.normalize("NFKC", s).replace("’", "'").replace("—", "-").replace("–", "-")
    return re.sub(r"\s+", " ", s).strip()


def key(s: str) -> str:
    """비교 키: 혼동 문자 정리, 한글 한 글자는 '~', 영문·숫자 외 제거, 공백 제거."""
    s = HANGUL.sub("~", light(s).lower()).translate(CONF)
    return re.sub(r"[^a-z0-9~#]", "", s)


def skel(s: str) -> str:
    """숫자 덩어리를 '#'로 바꾼 키(숫자만 바뀌는 문장 비교·unknown 중복 합치기용)."""
    return key(re.sub(r"\d[\d,]*", "#", light(s)))


def ratio(a: str, b: str) -> float:
    return difflib.SequenceMatcher(None, a, b, autojunk=False).ratio()


def threshold(n: int) -> float:
    if n <= 4:
        return 1.0
    if n <= 6:
        return 0.90
    if n <= 8:
        return 0.85
    if n <= 16:
        return 0.80
    return 0.78


def upper_share(s: str) -> float:
    letters = [c for c in s if c.isalpha() and c.isascii()]
    return sum(c.isupper() for c in letters) / len(letters) if letters else 0.0


def is_hangul_word(t: str) -> bool:
    return len(HANGUL.findall(t)) > len(LATIN.findall(t))


def is_hangul_w(w) -> bool:
    """낱말 객체 기준 한글 판정: 글자가 한글이거나, 보조(ko) 엔진이 이 자리를 한글로 읽은 경우."""
    return getattr(w, "hangul", False) or is_hangul_word(w.text)


def is_noise_token(t: str) -> bool:
    """줄 앞뒤에서 떼어 낼 잡음 낱말: 체크 상자·버튼 그림(1~2자 기호), 숫자, 한글 낱말."""
    if is_hangul_word(t):
        return True
    if re.fullmatch(r"[\d.,:%()/+\-]+", t):
        return True
    if t in ("A", "a", "I"):      # 관사·대명사 한 글자는 낱말로 봄
        return False
    return len(t) <= 2 and not re.fullmatch(r"[A-Za-z]{2}", t)


SENT_END = re.compile(r"[.!?:;][\"'”’)\]]*$")
# 줄 끝에 오면 다음 줄로 문장이 이어진다고 보는 낱말(OV5)
CONNECT = {"a", "an", "the", "of", "to", "and", "or", "but", "with", "for", "in", "on", "at", "by", "from", "as",
           "into", "onto", "your", "you", "his", "her", "their", "its", "our", "my", "this", "that", "these", "those",
           "is", "are", "be", "was", "were", "will", "can", "while", "when", "if", "than", "who", "which", "more",
           "most", "less", "per", "each", "every", "after", "before", "during", "against", "through", "without", "not"}


def is_flow_word(w) -> bool:
    """문장 흐름에서 '진짜 낱말'로 보는 것: 한글 자리가 아니고 영문 2글자 이상."""
    return not is_hangul_w(w) and len(LATIN.findall(w.text)) >= 2


def looks_like_tag(text: str) -> bool:
    """게이머 태그 모양(한 낱말에 영문과 숫자가 섞임) → 개인 정보로 보고 버립니다."""
    t = light(text)
    toks = [x for x in t.split() if not is_noise_token(x)]
    return len(toks) == 1 and bool(re.search(r"[A-Za-z]", toks[0])) and bool(re.search(r"\d", toks[0])) \
        and len(toks[0]) >= 5 and not re.fullmatch(r"[A-Za-z]{1,4}\d{1,2}", toks[0])


# ---------------------------------------------------------------- 사전
@dataclass
class Entry:
    id: str
    en: str
    ko: str
    kind: str
    note: str = ""
    key: str = ""
    caps: bool = False
    nwords: int = 0
    slots: list = field(default_factory=list)
    regex: re.Pattern | None = None
    skel: str = ""      # 숫자 틀 퍼지용(숫자 슬롯만 있을 때)

    @property
    def short(self) -> bool:
        return len(self.key) < 10


_CLS = {"o": "[o0]", "i": "[il1|!]", "l": "[li1|!]", "s": "[s5]", "g": "[g6]", "b": "[b8]",
        "0": "[0o]", "1": "[1il|]", "5": "[5s]", "6": "[6g]", "8": "[8b]"}
_SLOT_PAT = {"team": r"(.+?)", "name": r"(.+?)", "v": r"(.+)", "code": r"([a-z]{1,4} ?[0-9il|]{0,2})",
             "btn": r"(\S{1,4})?"}


# 숫자 슬롯: 영어 OCR 엔진은 1을 I·l·|로, 0을 O로 읽기도 함(예: 'CUT REACTION DRILL I').
# 숫자로 시작하거나, I·l·|로 시작하는 짧은 덩어리(3자 이하)만 허용합니다. 값은 num_value로 숫자로 고칩니다.
NUM_SLOT = r"(\d[\d,Il|Oo]*|[Il|][\dIl|Oo]{0,2})"
_NUM_FIX = str.maketrans({"I": "1", "l": "1", "|": "1", "O": "0", "o": "0"})


def num_value(v: str) -> str:
    # 숫자 앞에 붙은 소문자 i는 아이콘·점을 OCR이 읽은 것(예: 'i12 PLAYS')이라 뗍니다(OV2 2026-12-05).
    v = re.sub(r"^i(?=\d)", "", (v or "").strip())
    return v.translate(_NUM_FIX).replace(" ", "")


def is_num_slot(name: str) -> bool:
    return re.fullmatch(r"n\d*", name) is not None


# 부호·소수점 숫자 칸 {d}, {d2}…(OV2 2026-12-05): '-4 YARD RUSH', '0.0 AVG YDS'. 영어 OCR이 0을 O로, 1을 I로 읽는 것도 숫자로 고칩니다.
DEC_SLOT = r"(-?\s?\d[\d,.Il|Oo]*|-?\s?[Il|Oo][\d.Il|Oo]{0,3})"


def is_dec_slot(name: str) -> bool:
    return re.fullmatch(r"d\d*", name) is not None


def _lit_pattern(lit: str) -> str:
    out = []
    for c in lit.lower():
        if c == " ":
            out.append(r"\s*")
        elif c in _CLS:
            out.append(_CLS[c])
        elif c.isalnum():
            out.append(re.escape(c))
        elif c == "'":  # 아포스트로피: OCR이 빠뜨리거나 I·l·1로 읽음(글자를 삼키지 않게 후보를 좁힘)
            out.append(r"['`il|1]?")
        else:   # 문장 부호: OCR이 빠뜨리거나 다른 글자로 읽음
            out.append(r"\S?")
    return "".join(out)


def compile_template(en: str) -> tuple[re.Pattern, list[str], str]:
    parts = SLOT_RE.split(re.sub(r"[.!?,:;]+$", "", light(en)))
    pat, slots = [], []
    for i, p in enumerate(parts):
        if i % 2 == 0:
            pat.append(_lit_pattern(p))
        else:
            slots.append(p)
            pat.append(NUM_SLOT if is_num_slot(p) else DEC_SLOT if is_dec_slot(p) else _SLOT_PAT.get(p, r"(.+?)"))
    rx = re.compile(r"^(?:\S{1,2}\s+)?" + "".join(pat) + r"\s*[.!?,:;]*\s*$", re.I)
    sk = ""
    if all(is_num_slot(s) or s == "btn" for s in slots):
        # 숫자 슬롯과 버튼 그림 슬롯만 있으면 '#'로 바꾼 퍼지 비교를 허용(버튼 그림은 OCR이 숫자로 읽는 일이 많음)
        sk = key(SLOT_RE.sub("#", re.sub(r"[.!?,:;]+$", "", light(en))))
    return rx, slots, sk


def load_dict(path: str) -> list[Entry]:
    out = []
    with open(path, encoding="utf-8-sig", newline="") as f:
        rows = list(csv.reader(f, delimiter="\t", quoting=csv.QUOTE_NONE))
    hdr = rows[0]
    ix = {h: i for i, h in enumerate(hdr)}
    for r in rows[1:]:
        if not r or not r[0].strip() or r[0].startswith("#"):
            continue
        r = r + [""] * (len(hdr) - len(r))
        e = Entry(r[ix["id"]].strip(), r[ix["en"]].strip(), r[ix["ko"]].strip(), r[ix["kind"]].strip(),
                  r[ix.get("비고", 4)].strip() if len(r) > 4 else "")
        if not e.en:
            continue
        lit = SLOT_RE.sub("", e.en)
        e.caps = upper_share(lit) >= 0.9
        e.nwords = len(light(e.en).split())
        if e.kind == "template":
            e.regex, e.slots, e.skel = compile_template(e.en)
            e.key = key(SLOT_RE.sub("", e.en))
        else:
            e.key = key(e.en)
        out.append(e)
    return out


def _tokens(s: str) -> list[str]:
    out = []
    for t in light(s).split():
        k = key(t)
        if len(k) >= 3:
            out.append(k)
    return out


def token_overlap_ok(cand: str, en: str, slack: int = 0) -> bool:
    """퍼지 일치 보조 검사: 낱말 단위로도 맞는지 봅니다(글자 비율만 높고 낱말이 다른 경우 차단).
    예) 'MENTAL SKILL POINT' ↔ 'Spend a Skill Point'(0.81): 'mental'·'spend' 짝이 없음 → 거부.
    양쪽의 3글자 이상 낱말마다 상대 쪽에 짝(비율 0.6 이상, 또는 붙여 쓴 키 안에 포함)이 있어야 하며,
    낱말 4개당 1개까지는 짝이 없어도 됩니다(OCR이 낱말을 붙이거나 쪼개는 경우)."""
    a, b = _tokens(cand), _tokens(en)
    ka, kb = key(cand), key(en)

    def missing(src, other, other_key):
        n = 0
        for t in src:
            if t in other_key or any(ratio(t, o) >= 0.6 or (len(o) >= 3 and o in t) for o in other):
                continue
            n += 1
        return n
    return missing(b, a, ka) <= max(len(b) // 4, slack) and missing(a, b, kb) <= max(len(a) // 4, slack)


# 정도·방향 낱말(OV6 2026-12-14): 같은 묶음 낱말이 양쪽에 다 있는데 서로 다르면 퍼지로 맞추지 않습니다.
# 예) 'Slightly more likely to break tackles' ↔ 'Moderately more likely to break tackles.'(0.82, 낱말 짝 검사는 4개당 1개 예외로 통과)
DEGREE_GROUPS = [
    {"slightly", "moderately", "significantly", "greatly", "somewhat", "dramatically", "massively"},
    {"more", "less"},
    {"increased", "increases", "increase", "decreased", "decreases", "decrease", "reduced", "reduces", "reduce",
     "improved", "improves", "improve", "lowered"},
    {"faster", "slower"},
    {"higher", "lower"},
    {"gain", "loss"},
]


# 같은 뜻의 활용형은 한 낱말로 봄(increased/increases/increase 등 — 서로 막지 않음)
_DEG_STEM = {"increased": "increase", "increases": "increase", "decreased": "decrease", "decreases": "decrease",
             "reduced": "reduce", "reduces": "reduce", "improved": "improve", "improves": "improve"}


def degree_ok(cand: str, en: str) -> bool:
    a = set(re.findall(r"[a-z]+", light(cand).lower()))
    b = set(re.findall(r"[a-z]+", light(SLOT_RE.sub(" ", en)).lower()))
    a = {_DEG_STEM.get(w, w) for w in a}; b = {_DEG_STEM.get(w, w) for w in b}
    for g in DEGREE_GROUPS:
        ga, gb = a & g, b & g
        if ga and gb and not (ga & gb):
            return False
    return True


def popup_ok(c, en: str, r: float) -> bool:
    """경기 중 느낌표 알림(OV6): 'STIFF ARM!'·'FIRST DOWN!'·'RUSHING TOUCHDOWN!'은 굵게 기운 글꼴이라 OCR이 낱말 하나를
    통째로 망가뜨림('ST FF ARM!', 'IRSTDOWN!', 'RIJ HING OUCHDOWN!'). 낱말 3개 이하 항목은 짝 없는 낱말을 0개만 허용해서 놓쳤음.
    조건: 줄 전체 후보, OCR 글자와 사전 문구가 모두 '!'로 끝남, OCR 글자 70% 이상 대문자, 사전 키 20자 이하,
    글자 비율 0.84 이상 → 낱말 짝은 양쪽에서 1개까지 없어도 됨(RIJ HING OUCHDOWN! = 0.848).
    PASSING TOUCHDOWN!(사전에 없음) ↔ Rushing Touchdown!은 0.82라 안 붙음."""
    t = light(c.text)
    if not c.full or not t.endswith("!") or not light(en).endswith("!"):
        return False
    if r < 0.84 or len(key(en)) > 20 or upper_share(t) < 0.7:
        return False
    return token_overlap_ok(t, en, slack=1)


# ---------------------------------------------------------------- 결과
@dataclass
class Match:
    entry: Entry
    ko: str
    text: str                 # OCR 원문(후보)
    score: float
    word_ids: list            # (줄 번호, 단어 번호)
    line_ids: list
    box: tuple                # x, y, w, h (화면 픽셀)
    line_boxes: list          # 줄별 박스(여러 줄 문단 덮기용)
    limit_right: float | None = None   # 같은 줄 오른쪽 이웃(다른 글자·아이콘)이 시작하는 x. 한글을 이 앞에서 끝냄
    limit_left: float | None = None    # 같은 줄 왼쪽 이웃이 끝나는 x(오른쪽이 막혀 왼쪽으로 넓힐 때의 한계)


@dataclass
class UnknownBlock:
    text: str
    key: str
    box: tuple
    line_ids: list


@dataclass
class Result:
    matches: list
    unknowns: list
    lines: list
    suppressed: list = field(default_factory=list)   # 문장 속 낱말이라 그리지 않은 매칭(OV5, 진단용)


@dataclass
class _Cand:
    text: str
    wids: list
    lids: list
    full: bool           # 줄 전체(앞뒤 잡음 제외)
    multi: bool
    left_word: object = None
    right_word: object = None


def _union(boxes):
    x0 = min(b[0] for b in boxes); y0 = min(b[1] for b in boxes)
    x1 = max(b[0] + b[2] for b in boxes); y1 = max(b[1] + b[3] for b in boxes)
    return (x0, y0, x1 - x0, y1 - y0)


class Matcher:
    def __init__(self, dict_path: str, cfg: dict | None = None, base_dir: str | None = None):
        self.cfg = cfg or {}
        self.base = base_dir or os.path.dirname(os.path.abspath(dict_path))
        self.dict_path = dict_path
        self.privacy = self.cfg.get("privacy_zones", [])
        self.ignore_rx = [re.compile(p, re.I) for p in self.cfg.get("unknown_ignore_regex", [])]
        self.min_letters = self.cfg.get("unknown_min_letters", 5)
        self.max_line_h = self.cfg.get("max_line_height", 0.055)   # 화면 높이 대비. 이보다 큰 글자는 로고·배경 그림으로 봄
        self.team_keys = {key(t): t for t in TEAMS}
        self.reload()

    # --- 사전
    def reload(self):
        self.entries = load_dict(self.dict_path)
        self.mtime = os.path.getmtime(self.dict_path)
        self.by_key = {}
        for e in self.entries:
            if e.kind != "template":
                self.by_key.setdefault(e.key, []).append(e)
        self.plain = [e for e in self.entries if e.kind != "template"]
        self.templates = [e for e in self.entries if e.kind == "template"]

    def reload_if_changed(self) -> bool:
        try:
            if os.path.getmtime(self.dict_path) != self.mtime:
                self.reload()
                return True
        except OSError:
            pass
        return False

    def counts(self) -> dict:
        c = {}
        for e in self.entries:
            c[e.kind] = c.get(e.kind, 0) + 1
        return c

    # --- 후보
    def _in_privacy(self, box, W, H) -> bool:
        cx = (box[0] + box[2] / 2) / W; cy = (box[1] + box[3] / 2) / H
        return any(z[0] <= cx <= z[2] and z[1] <= cy <= z[3] for z in self.privacy)

    @staticmethod
    def _tbox(line):
        """글자 줄 박스와 글자 높이(중앙값). 버튼 그림처럼 큰 낱말은 빼고 계산합니다."""
        hs = sorted(w.h for w in line.words)
        mh = hs[len(hs) // 2]
        # 큰 낱말 중 버튼 그림(짧은 기호)만 뺌. 따옴표 등으로 박스가 커진 긴 영어 낱말은 줄 범위에 넣음(OV5)
        ws = [w for w in line.words if w.h <= mh * 1.5 or (len(w.text) >= 4 and len(LATIN.findall(w.text)) >= 3)] or line.words
        return _union([(w.x, w.y, w.w, w.h) for w in ws]), mh

    def _groups(self, lines, ok):
        """위아래로 이어지는 줄 묶음(문단).
        각 줄마다 바로 아래 '다음 줄'을 하나 고릅니다: 왼쪽 정렬 또는 가운데 정렬, 줄 사이 틈이 글자 높이의 1.6배 이내,
        글자 높이 비율 0.7~1.4. 두 줄이 같은 다음 줄을 고르면 틈이 작은 쪽만 잇습니다."""
        idx = [i for i in range(len(lines)) if ok[i]]
        tb = {i: self._tbox(lines[i]) for i in idx}
        nxt = {}
        for i in idx:
            a, lh = tb[i]
            best = None
            for j in idx:
                if j == i:
                    continue
                b, jh = tb[j]
                gap = b[1] - (a[1] + a[3])
                if not (-0.3 * lh <= gap <= 1.6 * lh) or not (0.7 <= jh / lh <= 1.4):
                    continue
                left_ok = abs(b[0] - a[0]) <= 1.5 * lh
                center_ok = abs((b[0] + b[2] / 2) - (a[0] + a[2] / 2)) <= 2.0 * lh
                if left_ok or center_ok:
                    if best is None or gap < best[0]:
                        best = (gap, j)
            if best:
                nxt[i] = best
        prev = {}
        for i, (gap, j) in nxt.items():
            if j not in prev or gap < nxt[prev[j]][0]:
                prev[j] = i
        link = {i: j for j, i in prev.items()}
        groups = []
        for i in sorted(idx, key=lambda i: tb[i][0][1]):
            if i in prev:
                continue
            g = [i]
            while g[-1] in link and len(g) < 8 and link[g[-1]] not in g:
                g.append(link[g[-1]])
            groups.append(g)
        return groups

    def _trim(self, words):
        a, b = 0, len(words)
        while a < b and (is_noise_token(words[a].text) or is_hangul_w(words[a])):
            a += 1
        while b > a and (is_noise_token(words[b - 1].text) or is_hangul_w(words[b - 1])):
            b -= 1
        return a, b

    @staticmethod
    def _gap_groups(words, mh):
        """한 줄을 큰 가로 틈(글자 높이의 1.5배 초과) 기준으로 나눈 (시작, 끝) 목록."""
        out, s = [], 0
        for k in range(1, len(words)):
            if words[k].x - (words[k - 1].x + words[k - 1].w) > 1.5 * mh:
                out.append((s, k)); s = k
        out.append((s, len(words)))
        return out

    def _candidates(self, lines, ok):
        cands = []
        trims = {}
        for li, ln in enumerate(lines):
            if not ok[li]:
                continue
            ws = ln.words
            a, b = self._trim(ws)
            trims[li] = (a, b)
            if b <= a:
                continue
            seen = set()

            def add(s, e, full):
                if (s, e) in seen or e <= s:
                    return
                if any(is_hangul_w(w) for w in ws[s:e]):
                    return
                seen.add((s, e))
                cands.append(_Cand(" ".join(w.text for w in ws[s:e]), [(li, k) for k in range(s, e)], [li], full, False,
                                   ws[s - 1] if s > 0 else None, ws[e] if e < len(ws) else None))
            add(a, b, True)
            add(0, len(ws), True)
            n = len(ws)
            for s in range(n):
                for e in range(s + 1, min(n, s + 4) + 1):
                    add(s, e, False)
            # 큰 가로 틈으로 나뉜 낱말 묶음(예: 탭 줄 'PLAY   HEAD COACH   MY DIVISION'): 묶음마다 줄 전체처럼 취급
            mh = self._tbox(ln)[1]
            gg = self._gap_groups(ws, mh)
            if len(gg) > 1:
                for s, e in gg:
                    a2, b2 = self._trim(ws[s:e])
                    add(s + a2, s + b2, True)
        # 같은 높이에서 OCR이 두 줄로 쪼갠 글자 잇기(예: 'BENCH' + 'p R ESS')
        idx = [i for i in range(len(lines)) if ok[i]]
        for i in idx:
            a_box, ah = self._tbox(lines[i])
            for j in idx:
                if j == i:
                    continue
                b_box, bh = self._tbox(lines[j])
                gap = b_box[0] - (a_box[0] + a_box[2])
                if not (-0.2 * ah <= gap <= 1.5 * ah) or not (0.7 <= bh / ah <= 1.4):
                    continue
                if abs((a_box[1] + a_box[3] / 2) - (b_box[1] + b_box[3] / 2)) > 0.3 * ah:
                    continue
                wa, wb = lines[i].words, lines[j].words
                if any(is_hangul_w(w) for w in wa + wb):
                    continue
                for (sa, ea), (sb, eb) in (((0, len(wa)), (0, len(wb))), (self._trim(wa), self._trim(wb))):
                    if ea <= sa or eb <= sb:
                        continue
                    ws2 = wa[sa:ea] + wb[sb:eb]
                    cands.append(_Cand(" ".join(w.text for w in ws2), [(i, k) for k in range(sa, ea)] + [(j, k) for k in range(sb, eb)],
                                       [i, j], True, False))
        for g in self._groups(lines, ok):
            for s in range(len(g)):
                for e in range(s + 2, len(g) + 1):
                    lids = g[s:e]
                    parts, wids = [], []
                    for li in lids:
                        a, b = trims.get(li, (0, 0))
                        if b <= a:
                            break
                        parts.append(" ".join(w.text for w in lines[li].words[a:b]))
                        wids += [(li, k) for k in range(a, b)]
                    else:
                        cands.append(_Cand(" ".join(parts), wids, lids, True, True))
        return cands

    # --- 문장 흐름(OV5): 짧은 매칭이 문장 한가운데 낱말인지 판정
    def _continues(self, la, lb, sa, sb) -> bool:
        """줄 la의 마지막 묶음 sa 다음에 줄 lb의 첫 묶음 sb로 문장이 이어지는지(줄바꿈된 문장).
        - 앞 줄이 . ! ? : ; 로 끝나면 끊김. 체크 상자·글머리표로 시작하는 줄은 새 항목.
        - 앞 줄이 연결어(the, of, and …)로 끝나면 이어짐.
        - 앞 줄이 낱말 3개 이상(또는 '-'로 끝남)이고 다음 줄이 소문자로 시작하면 이어짐(OCR이 I를 l로 읽은 'lmpact'는 대문자로 봄).
        - 둘 다 대문자 줄이고 앞 줄이 낱말 4개 이상이면 이어짐('OFFENSE HAS A GREATLY REDUCED' / 'FUMBLE CHANCE')."""
        wa = la.words[sa[-1]]; wb = lb.words[sb[0]]
        if sb[0] > 0 and not re.search(r"[A-Za-z0-9]", lb.words[sb[0] - 1].text):
            return False
        ta, tb = wa.text.strip(), wb.text.strip()
        if not ta or not tb or SENT_END.search(ta):
            return False
        nwa = sum(1 for k in sa if is_flow_word(la.words[k]))
        if re.sub(r"[^a-z]", "", ta.lower()) in CONNECT and ta[-1].isalpha():
            return True
        low = tb[0].isalpha() and tb[0].islower() and not re.match(r"l[^aeiouyl\W]", tb)
        if low and (nwa >= 3 or ta[-1] in "-–"):
            return True
        txa = " ".join(la.words[k].text for k in sa); txb = " ".join(lb.words[k].text for k in sb)
        return upper_share(txa) >= 0.9 and upper_share(txb) >= 0.9 and nwa >= 4

    def _flow_units(self, lines, ok):
        """문장 흐름 단위 목록과 낱말 → (단위 번호, 위치) 지도.
        단위 = 한 줄의 큰 틈 묶음(앞뒤 잡음 뗌) + 문장이 이어지는 아래 줄 묶음들."""
        segs = {}
        for li, ln in enumerate(lines):
            if not ok[li] or not ln.words:
                continue
            mh = self._tbox(ln)[1]
            out = []
            for s, e in self._gap_groups(ln.words, mh):
                a, b = self._trim(ln.words[s:e])
                if b > a:
                    out.append(list(range(s + a, s + b)))
            if out:
                segs[li] = out
        nxt = {}
        for g in self._groups(lines, ok):
            for i, j in zip(g, g[1:]):
                if len(segs.get(i, [])) == 1 and len(segs.get(j, [])) == 1 \
                        and self._continues(lines[i], lines[j], segs[i][0], segs[j][0]):
                    nxt[i] = j
        has_prev = set(nxt.values())
        units, where = [], {}
        for li in sorted(segs):
            for si, seg in enumerate(segs[li]):
                if li in has_prev and len(segs[li]) == 1:
                    continue                # 위 줄 단위에 이어 붙음
                u = [(li, k) for k in seg]
                cur = li
                while cur in nxt and len(segs[cur]) == 1:
                    cur = nxt[cur]
                    u += [(cur, k) for k in segs[cur][0]]
                for p, wid in enumerate(u):
                    where[wid] = (len(units), p)
                units.append(u)
        return units, where

    def _boundary_gap(self, lines, w1, w2) -> bool:
        """같은 줄의 두 낱말 사이가 글자 높이 1.2배 이상 떨어졌는지(탭·라벨 사이 = 문장 경계)."""
        if w1[0] != w2[0]:
            return False
        a = lines[w1[0]].words[w1[1]]; b = lines[w2[0]].words[w2[1]]
        h = max(a.h, b.h)
        return b.x - (a.x + a.w) >= 1.2 * h

    @staticmethod
    def _is_sep(t: str) -> bool:
        """항목 구분 기호: 글자·숫자 없는 낱말(- | • @ /), 세로줄을 읽은 I·l, vs."""
        t = t.strip()
        return not re.search(r"[A-Za-z0-9]", t) or t in ("I", "l", "|") or t.lower().rstrip(".") == "vs"

    def _embedded(self, c: _Cand, e: Entry, lines, flow, hit_words=frozenset()) -> bool:
        """짧은 매칭(낱말 3개 이하)이 문장 흐름 한가운데에 있는지(앞이나 뒤에 같은 문장 낱말이 붙어 있음).
        이웃 낱말이 구분 기호이거나 다른 사전 후보(hit_words)에 들어 있으면 경계로 봅니다(목록·표의 나란한 라벨)."""
        units, where = flow
        ws = [lines[li].words[k] for li, k in c.wids]
        if sum(1 for w in ws if is_flow_word(w)) > 3:
            return False
        ins = [wid for wid in c.wids if wid in where]
        if not ins:
            return False
        u0, p0 = where[ins[0]]; u1, p1 = where[ins[-1]]
        # 앞쪽 경계
        unit = units[u0]
        start_ok = True
        for j in range(p0 - 1, -1, -1):
            if self._boundary_gap(lines, unit[j], unit[j + 1]):
                break
            wj = lines[unit[j][0]].words[unit[j][1]]
            if SENT_END.search(wj.text.strip()) or self._is_sep(wj.text) or unit[j] in hit_words:
                break
            if is_flow_word(wj):
                start_ok = False
                break
        if not start_ok:
            return True
        # 뒤쪽 경계
        unit = units[u1]
        last = lines[unit[p1][0]].words[unit[p1][1]]
        if SENT_END.search(last.text.strip()):
            return False
        for j in range(p1 + 1, len(unit)):
            if self._boundary_gap(lines, unit[j - 1], unit[j]):
                return False
            wj = lines[unit[j][0]].words[unit[j][1]]
            if self._is_sep(wj.text) or unit[j] in hit_words:
                return False
            if is_flow_word(wj):
                # 사전 문장이 마침표로 끝나고 다음 낱말이 대문자로 시작 = OCR이 마침표를 빠뜨린 문장 끝
                if re.search(r"[.!?]$", e.en.strip()) and wj.text.strip()[:1].isupper():
                    return False
                return True
        return False

    # --- 비교
    def _isolated(self, c: _Cand, lines) -> bool:
        if c.full or c.multi:
            return True
        ws = [lines[li].words[k] for li, k in c.wids]
        h = max(w.h for w in ws)
        for nb, edge in ((c.left_word, "l"), (c.right_word, "r")):
            if nb is None or is_noise_token(nb.text) or not LATIN.search(nb.text):
                continue
            gap = (ws[0].x - (nb.x + nb.w)) if edge == "l" else (nb.x - (ws[-1].x + ws[-1].w))
            if gap < 1.2 * h:
                return False
        return True

    def _fill_slots(self, e: Entry, vals: list) -> tuple[str, bool]:
        ko = e.ko
        for name, v in zip(e.slots, vals):
            v = (v or "").strip()
            if is_num_slot(name) or is_dec_slot(name):
                v = num_value(v)
            elif name == "team":
                t = self._team(v)
                if not t:
                    return "", False
                v = t
            elif name == "name":
                if not LATIN.search(v) or len(v.split()) > 4:
                    return "", False
            elif name == "code":
                v = re.sub(r"(?<=[A-Za-z])[Il|]$", "1", v.upper().replace(" ", ""))
            ko = ko.replace("{" + name + "}", v)
        return ko, True

    def _team(self, v: str) -> str:
        k = key(v)
        if k in self.team_keys:
            return self.team_keys[k]
        best = max(self.team_keys, key=lambda t: ratio(k, t))
        return self.team_keys[best] if ratio(k, best) >= 0.8 else ""

    def _match_cand(self, c: _Cand, lines):
        ck = key(c.text)
        if len(ck) < 2:
            return []
        out = []
        caps_ok = upper_share(c.text) >= 0.7
        # 1) 일반 항목: 완전 일치 → 퍼지
        for e in self.by_key.get(ck, []):
            out.append((e, 1.0, e.ko))
        if not out:
            L = len(ck)
            for e in self.plain:
                n = len(e.key)
                if n <= 4 or abs(n - L) > max(2, 0.3 * n):
                    continue
                sm = difflib.SequenceMatcher(None, ck, e.key, autojunk=False)
                th = threshold(n)
                if sm.real_quick_ratio() < th or sm.quick_ratio() < th:
                    continue
                r = sm.ratio()
                if r >= th and (r >= 0.95 or token_overlap_ok(c.text, e.en) or popup_ok(c, e.en, r)) \
                        and degree_ok(c.text, e.en):
                    out.append((e, r, e.ko))
        # 2) 틀
        lt = light(c.text)
        for e in self.templates:
            m = e.regex.match(lt)
            if m:
                ko, ok = self._fill_slots(e, list(m.groups()))
                if ok:
                    out.append((e, 0.99, ko))
                    continue
            if e.skel and "[정확]" not in e.note:   # 비고에 [정확]: 정규식이 맞을 때만(숫자만 퍼지 비교 안 함, OV2)
                nums = re.findall(r"\d[\d,]*", lt)
                nslots = [x for x in e.slots if is_num_slot(x)]
                if len(nums) < len(nslots):
                    continue
                cs = skel(lt)
                n = len(e.skel)
                if abs(len(cs) - n) > max(2, 0.3 * n):
                    continue
                r = ratio(cs, e.skel)
                if r >= max(threshold(n), 0.82):
                    it = iter(nums)
                    ko, ok = self._fill_slots(e, [next(it) if is_num_slot(x) else "" for x in e.slots])
                    if ok:
                        out.append((e, r, ko))
        res = []
        for e, r, ko in out:
            if c.multi and "[한줄]" in e.note:   # 비고에 [한줄]: 여러 줄 묶음으로는 맞추지 않음(로고 방지)
                continue
            if "[대문자]" in e.note and not caps_ok:   # 비고에 [대문자]: 대문자 전광판 글자만(소문자 자막 안 조각 방지, OV2)
                continue
            if e.short:
                if e.caps and not caps_ok and not c.full:
                    continue
                if not self._isolated(c, lines):
                    continue
            res.append((e, r, ko))
        # 한 후보에는 가장 잘 맞는 항목 하나만(점수 → 사전 키 길이 순)
        res.sort(key=lambda t: (-t[1], -len(t[0].key)))
        return res[:1]

    # --- 본체
    def match(self, lines, W: int, H: int, force: bool = False) -> Result:
        """force=True: unknown 거르기를 느슨하게(단축키로 '지금 화면 강제 기록'할 때)."""
        ok = []
        for ln in lines:
            bad = self._in_privacy(ln.box, W, H) or looks_like_tag(ln.text) or self._tbox(ln)[1] > self.max_line_h * H \
                or getattr(ln, "src", "").endswith("-hangul")      # 보조 엔진의 한글 표시 줄(덮기 금지 정보만)
            ok.append(not bad)
        cands = self._candidates(lines, ok)
        hits = []
        for c in cands:
            for e, r, ko in self._match_cand(c, lines):
                hits.append((len(key(c.text)) * r, r, c, e, ko))
        # 같은 항목이 겹치는 여러 후보에 걸리면 점수가 가장 높은 후보만 남깁니다
        # (예: 제목+본문 두 줄 묶음 0.94 대신 본문만 1.00 → 제목은 따로 매칭)
        best = {}
        for h in hits:
            best.setdefault(h[3].id, []).append(h)
        kept = []
        alts = {}       # OV6: 앞 후보에 밀려난 같은 항목의 겹치는 후보(앞 후보가 문장 속 낱말로 막히면 대신 써 봄)
        for eid, hs in best.items():
            hs.sort(key=lambda h: (-h[1], len(h[2].wids)))   # 같은 점수면 앞뒤 잡음(체크 상자 등)을 뗀 쪽
            taken = []
            for h in hs:
                ws = set(h[2].wids)
                owner = next((th for tw, th in taken if ws & tw), None)
                if owner is not None:
                    alts.setdefault(id(owner), []).append(h)
                    continue
                taken.append((ws, h)); kept.append(h)
        hits = kept
        # 긴 문구 우선: 덮는 글자 수 × 점수가 큰 후보부터 단어를 차지
        hits.sort(key=lambda h: (-h[0], -h[1], len(h[2].wids)))
        used = set(); matches = []
        consumed_lines = set()
        flow = self._flow_units(lines, ok)
        hit_words = frozenset(w for h in hits for w in h[2].wids)    # 사전 후보가 된 낱말(이웃이면 경계)
        suppressed = []
        for h0 in hits:
            _, r, c, e, ko = h0
            if any(w in used for w in c.wids):
                continue
            if self._embedded(c, e, lines, flow, hit_words - set(c.wids)):
                suppressed.append((e, c.text))      # 문장 한가운데 낱말: 그리지 않고 낱말도 차지하지 않음(ignore 항목도: 문장이 unknown에 통째로 남게)
                # OV6: 같은 항목이 막힌 후보를 감싸는 더 긴 후보(줄 전체 등)로도 맞았으면 그것을 대신 씁니다.
                # 예) 'HING OUCHDOWN!'(0.87)은 앞 낱말 'RIJ' 때문에 막힘 → 줄 전체 'RIJ HING OUCHDOWN!'(0.85, 느낌표 알림 규칙)
                sub = set(c.wids)
                alt = next((h2 for h2 in sorted(alts.get(id(h0), []), key=lambda h: (-h[1], len(h[2].wids)))
                            if sub < set(h2[2].wids) and not any(w in used for w in h2[2].wids)
                            and not self._embedded(h2[2], h2[3], lines, flow, hit_words - set(h2[2].wids))), None)
                if alt is None:
                    continue
                _, r, c, e, ko = alt
            used.update(c.wids)
            consumed_lines.update(c.lids)
            if e.kind == "ignore":
                continue
            ws = [lines[li].words[k] for li, k in c.wids]
            lbs = []
            for li in c.lids:
                lw = [lines[li].words[k] for (l2, k) in c.wids if l2 == li]
                if lw:
                    lbs.append(_union([(w.x, w.y, w.w, w.h) for w in lw]))
            box = _union([(w.x, w.y, w.w, w.h) for w in ws])
            matches.append(Match(e, ko, c.text, r, c.wids, c.lids, box, lbs,
                                 *(self._limits(box, set(c.wids), lines) if len(lbs) == 1 else (None, None))))
        # unknown: 매칭된 단어가 하나도 없는 영어 줄 → 문단으로 묶기
        used_lines = {li for li, _ in used}
        cand_lines = []
        for li, ln in enumerate(lines):
            if not ok[li] or li in used_lines:
                cand_lines.append(False); continue
            t = light(ln.text)
            lat = len(LATIN.findall(t)); hg = len(HANGUL.findall(t))
            hw = sum(1 for w in ln.words if is_hangul_w(w))
            cand_lines.append(lat >= 3 and hg <= 1 and hw * 2 < len(ln.words))
        # 매칭된 줄에 남은 영어 낱말 4개 이상이 이어지면(문장 일부만 사전에 있음) 그 부분도 unknown 후보(OV5)
        ulines = list(lines)
        for li in sorted(used_lines):
            if li >= len(lines) or not ok[li]:
                continue
            run = []
            for k, wd in enumerate(lines[li].words + [None]):
                if wd is not None and (li, k) not in used and not is_hangul_w(wd):
                    run.append(wd); continue
                if sum(1 for x in run if is_flow_word(x)) >= 4:
                    ulines.append(type(lines[li])(" ".join(x.text for x in run), list(run), getattr(lines[li], "src", "")))
                    cand_lines.append(True)
                run = []
        unknowns = []
        for g in self._groups(ulines, cand_lines):
            parts = []
            for li in g:
                ws = ulines[li].words
                a, b = self._trim(ws)
                parts.append(" ".join(w.text for w in ws[a:b]))
            text = light(" ".join(p for p in parts if p))
            if not self._unknown_ok(text, force):
                continue
            unknowns.append(UnknownBlock(text, skel(text), _union([ulines[li].box for li in g]), g))
        return Result(matches, unknowns, lines, suppressed)

    @staticmethod
    def _limits(box, own, lines):
        """같은 줄 높이에서 박스 오른쪽에 가장 가까운 다른 낱말(글자·아이콘)의 시작 x, 왼쪽에 가장 가까운 낱말의 끝 x."""
        x, y, w, h = box
        right = left = None
        for li, ln in enumerate(lines):
            for k, wd in enumerate(ln.words):
                if (li, k) in own:
                    continue
                ov = min(y + h, wd.y + wd.h) - max(y, wd.y)
                if ov < 0.5 * min(h, wd.h):
                    continue
                if x + w - 0.2 * h <= wd.x <= x + w + 12 * h:
                    if right is None or wd.x < right:
                        right = wd.x
                end = wd.x + wd.w
                if x - 12 * h <= end <= x + 0.2 * h:
                    if left is None or end > left:
                        left = end
        return right, left

    def _unknown_ok(self, text: str, force: bool = False) -> bool:
        if not text:
            return False
        letters = len(LATIN.findall(text))
        if letters < (3 if force else self.min_letters):
            return False
        if looks_like_tag(text):
            return False
        clean = len(re.findall(r"[A-Za-z0-9 .,'!?:&\-/()]", text)) / len(text)
        if clean < 0.8 and not force:
            return False
        if not re.search(r"[aeiouyAEIOUY]", text):
            return False
        if not any(len(re.sub(r"[^A-Za-z]", "", w)) >= 3 for w in text.split()):
            return False
        return not any(rx.search(text) for rx in self.ignore_rx)


# ---------------------------------------------------------------- unknown.tsv
class UnknownStore:
    """unknown.tsv 누적 저장. 열: en, count, first_seen, last_seen, crop, source, key.
    같은 key(숫자→#)는 합치고, 키가 0.92 이상 비슷하면 OCR 흔들림으로 보고 같은 항목으로 합칩니다."""
    HDR = ["en", "count", "first_seen", "last_seen", "crop", "source", "key"]

    def __init__(self, path: str, crop_dir: str):
        self.path = path; self.crop_dir = crop_dir
        self.rows: dict[str, dict] = {}
        self.dirty = False
        self._present: set = set()       # 실시간: 직전 화면에 이미 있던 키(같은 장면 반복 계산 방지)
        if os.path.exists(path):
            with open(path, encoding="utf-8-sig", newline="") as f:
                rd = csv.reader(f, delimiter="\t", quoting=csv.QUOTE_NONE)
                hdr = next(rd, None)
                for r in rd:
                    if len(r) >= 7:
                        row = {h: self._clean(v) for h, v in zip(self.HDR, r)}
                        if not row["count"].isdigit():      # 깨진 줄(예전 파일)은 건너뜀
                            continue
                        self.rows[row["key"]] = row

    @staticmethod
    def _clean(v) -> str:
        """TSV 한 칸에 안전한 글자만 남김(OV4 2026-12-05): 탭·줄바꿈은 공백, 큰따옴표는 작은따옴표.
        OCR이 '"MetLife'처럼 큰따옴표를 읽으면 엑셀·pandas·기본 csv가 칸을 여러 줄로 이어 붙여 행이 깨졌음."""
        return re.sub(r"[\t\r\n\x0b\x0c\x85\u2028\u2029]+", " ", str(v)).replace('"', "'")

    def _find(self, k: str) -> str | None:
        if k in self.rows:
            return k
        for k2 in self.rows:
            if abs(len(k2) - len(k)) <= max(2, len(k) * 0.1) and ratio(k, k2) >= 0.92:
                return k2
        return None

    def add(self, blocks, image=None, source: str = "", continuous: bool = False, scale_hint: float = 1.0):
        now = time.strftime("%Y-%m-%d %H:%M:%S")
        present = set(); new = 0
        for b in blocks:
            k0 = self._find(b.key)
            k = k0 or b.key
            present.add(k)
            if continuous and k in self._present:
                continue          # 같은 화면이 계속 떠 있는 동안에는 한 번만 셉니다
            if k0 is None:
                crop = ""
                if image is not None and self.crop_dir:     # crop_dir가 비면 조각 그림을 저장하지 않음(배포 기본값)
                    crop = self._save_crop(image, b.box, k)
                self.rows[k] = {"en": self._clean(b.text), "count": "1", "first_seen": now, "last_seen": now,
                                "crop": crop, "source": source, "key": k}
                new += 1
            else:
                r = self.rows[k0]
                r["count"] = str(int(r["count"]) + 1); r["last_seen"] = now
            self.dirty = True
        if continuous:
            self._present = present
        return new

    def _save_crop(self, image, box, k) -> str:
        os.makedirs(self.crop_dir, exist_ok=True)
        x, y, w, h = box
        pad = max(8, int(h * 0.15))
        W, H = image.size
        x0, y0 = max(0, int(x - pad)), max(0, int(y - pad))
        x1, y1 = min(W, int(x + w + pad)), min(H, int(y + h + pad))
        name = hashlib.sha1(k.encode()).hexdigest()[:12] + ".png"
        p = os.path.join(self.crop_dir, name)
        image.crop((x0, y0, x1, y1)).convert("RGB").save(p)
        return os.path.relpath(p, os.path.dirname(self.path)).replace("\\", "/")

    def save(self):
        if not self.dirty:
            return
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8", newline="") as f:
            f.write("\t".join(self.HDR) + "\n")
            for r in sorted(self.rows.values(), key=lambda r: (-int(r["count"]), r["first_seen"])):
                f.write("\t".join(self._clean(r[h]) for h in self.HDR) + "\n")
        os.replace(tmp, self.path)
        self.dirty = False


def load_config(path: str) -> dict:
    import json
    with open(path, encoding="utf-8") as f:
        cfg = json.load(f)
    base = os.path.dirname(os.path.abspath(path))
    for k in ("dict", "unknown", "unknown_crops"):
        if cfg.get(k) and not os.path.isabs(cfg[k]):     # 빈 값(예: unknown_crops "" = 저장 안 함)은 그대로 둠
            cfg[k] = os.path.join(base, cfg[k])
    cfg["_base"] = base
    return cfg
