"""Caption display style (presets + config file) and the text logic of the caption window:
splitting long Korean lines into readable chunks, balanced 2-line wrapping, and timing the chunks to the speech.

Pure Python (no Qt): text measuring is passed in as a callable, so the same code drives the live window and the
offline sample renderer (devtools/render_caption_samples.py).

Config file: %LOCALAPPDATA%\\MaddenKR\\captions\\caption_display.json (optional; re-read while running).  Keys = STYLE_KEYS.
  {"preset": "A", "position": "top", "font_px": 42}
Sizes are in pixels at a 1080-pixel-high screen and scale with the screen height (DPI independent: Qt works in
logical pixels).  Widths are fractions of the 16:9 "UI area" (on an ultrawide screen the game HUD stays inside a
centred 16:9 area, so the caption width follows that, not the full screen width).
"""
import json
import os
import re

# ---------------------------------------------------------------------------------------------------------------
# styles

DEFAULT_STYLE = {
    'preset': 'A',
    'font': 'seol_bold',        # seol_bold | seol_black | malgun | any installed family name
    'font_px': 40,              # glyph size at 1080p
    'text_color': '#FFFFFF',
    'outline_px': 3.5,          # dark outline around the glyphs (0 = none)
    'outline_color': '#000000',
    'shadow_px': 3,             # soft drop shadow offset (0 = none)
    'box_opacity': 0.62,        # dark box behind the text, 0 = no box
    'box_color': '#0B0E14',
    'box_radius_px': 10,
    'position': 'top',          # top | upper | bottom
    'margin_px': 26,            # distance from the screen edge (top / bottom) at 1080p
    'upper_y': 0.15,            # 'upper' position: box top as a fraction of the screen height
    'max_width': 0.40,          # widest text line, fraction of the 16:9 UI width (clears the play-call boxes)
    'max_lines': 2,
    'line_gap': 1.28,           # line spacing factor
    'tail_s': 0.8,              # keep the last chunk this long after the speech ends
    'min_chunk_s': 1.1,         # every chunk stays at least this long (+ per-character reading time)
    'read_cps': 14.0,           # reading speed used for that minimum (Korean characters per second)
    'max_hold_s': 14.0,         # safety cap for one caption
    'screen': 0,
    # --- two caption slots (CAP2, 2026-12-16): commentary slot (everything but 'pa') + a smaller PA-announcer slot above
    'pa_enabled': True,         # false = no announcer captions at all
    'pa_scale': 0.7,            # PA slot glyph size / outline / shadow relative to the commentary slot
    'pa_box_scale': 1.0,        # PA box opacity relative to the commentary box (CAP5: same as commentary; was 0.85)
    'pa_gap_px': 0,             # extra space between the two slots at 1080p (the slots already carry outline padding)
    'skip_banks': 'cadence,pchat',   # banks decoded but never shown (players' voices); comma list or JSON list
    'queue_cut_s': 1.0,         # a queued caption waits at most this long for the caption on screen (then cuts it)
    'min_visible_s': 0.7,       # ... but never cuts a caption that has been on screen for less than this
    'queue_max_wait_s': 1.5,    # a queued caption older than this is skipped when a newer one waits behind it
    'protect_cap_s': 1.0,       # the last chunk of a caption is protected from replacement for min(its minimum, this)
    # --- speaker colours (CAP5, 2026-12-17): commentary chunks coloured by who speaks (tools/captions/speaker.tsv)
    'speaker_colors': True,     # false = every commentary chunk in text_color
    'caster_color': '#FFFFFF',  # play-by-play caster (Brandon Gaudin / Kate Scott)
    'analyst_color': '#7FD6FF', # analyst (Charles Davis / Brock Huard)
    'pa_text_color': '#BDBDBD', # PA-announcer slot text
    # --- line-by-line reveal (CAP8, 2026-12-17): a two-line chunk shows its first line first, the second line is added
    # when that part is spoken (box and line positions stay fixed for the final two lines).  false = whole chunk at once
    'line_reveal': True,
    'line_reveal_min_s': 3.0,   # a chunk whose speech takes less than this is shown whole, at once
    'pause_snap_s': 0.5,        # the second line snaps to a speech pause (tools/captions/pauses.tsv) at most this far
                                # from its (speech-aware) proportional time; no pause table / no pause near = no snap
    'pa_pause_snap_s': 1.0,     # same for the PA-announcer slot (it drags words, so its estimate is off by more)
    'pause_chunk_snap': False,  # chunk boundaries snap to pauses too (only used with line_reveal)
    'line_reveal_split_single': True,   # a long one-line chunk (speech >= line_reveal_min_s) with a sentence end / comma /
                                        # clause ending inside is shown as two lines, the second added when spoken
                                        # (only with line_reveal)
}
COLOR_KEYS = ('text_color', 'caster_color', 'analyst_color', 'pa_text_color')
STYLE_KEYS = tuple(DEFAULT_STYLE)

# Selectable presets (config "preset" or --style).  Only the keys that differ from DEFAULT_STYLE.
PRESETS = {
    'A': {'_name': '위쪽 · 흰 글자 · 반투명 상자 (기본)'},
    'B': {'_name': '위쪽 · 큰 글자 · 진한 상자', 'font_px': 46, 'box_opacity': 0.78, 'max_width': 0.40,
          'outline_px': 3.0},
    'C': {'_name': '위쪽 · 노란 글자 · 상자 없음 · 굵은 테두리', 'font': 'seol_black', 'font_px': 42,
          'text_color': '#FFE14D', 'box_opacity': 0.0, 'outline_px': 7.0, 'shadow_px': 4},
    'D': {'_name': '중간 위 · 흰 글자 · 옅은 상자', 'position': 'upper', 'box_opacity': 0.45,
          'outline_px': 4.0},
    'E': {'_name': '아래 (점수판 바로 위) · 흰 글자 · 반투명 상자', 'position': 'bottom', 'margin_px': 74,
          'max_width': 0.62},
    'F': {'_name': '위쪽 · 작은 글자 · 옅은 상자 (방해 최소)', 'font_px': 34, 'box_opacity': 0.40,
          'outline_px': 2.5, 'max_width': 0.38, 'margin_px': 18},
}
POSITIONS = {'top': '위쪽 가운데', 'upper': '중간 위', 'bottom': '아래 (점수판 위)'}


def config_path(root=None):
    from . import paths
    return paths.display_config_path()


def read_config(path):
    try:
        with open(path, encoding='utf-8-sig') as f:
            cfg = json.load(f)
        return cfg if isinstance(cfg, dict) else {}
    except (OSError, ValueError):
        return {}


def write_config(path, updates, replace=False):
    cfg = {} if replace else read_config(path)
    cfg.update(updates)
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def resolve_style(cfg=None, overrides=None):
    """DEFAULT_STYLE <- preset (from overrides, else cfg) <- cfg keys <- overrides (CLI).  Unknown keys ignored."""
    cfg, overrides = dict(cfg or {}), {k: v for k, v in (overrides or {}).items() if v is not None}
    preset = str(overrides.get('preset') or cfg.get('preset') or DEFAULT_STYLE['preset']).upper()
    if preset not in PRESETS:
        preset = DEFAULT_STYLE['preset']
    st = dict(DEFAULT_STYLE)
    st.update({k: v for k, v in PRESETS[preset].items() if not k.startswith('_')})
    if 'preset' in overrides and str(overrides['preset']).upper() != str(cfg.get('preset', '')).upper():
        cfg = {k: v for k, v in cfg.items() if k in ('screen', 'font')}   # a preset given on the command line wins
    for src in (cfg, overrides):
        for k, v in src.items():
            if k in DEFAULT_STYLE and k != 'preset':
                try:
                    if isinstance(DEFAULT_STYLE[k], bool):
                        st[k] = v if isinstance(v, bool) else str(v).strip().lower() in ('1', 'true', 'yes', 'on')
                    elif k == 'skip_banks':
                        st[k] = ','.join(v) if isinstance(v, (list, tuple)) else str(v)
                    elif isinstance(DEFAULT_STYLE[k], str):
                        st[k] = str(v)
                    else:
                        st[k] = type(DEFAULT_STYLE[k])(v)
                except (TypeError, ValueError):
                    pass
    st['preset'] = preset
    if st['position'] not in POSITIONS:
        st['position'] = 'top'
    st['max_lines'] = max(1, min(3, int(st['max_lines'])))
    st['box_opacity'] = max(0.0, min(1.0, float(st['box_opacity'])))
    st['pa_scale'] = max(0.4, min(1.0, float(st['pa_scale'])))
    st['pa_box_scale'] = max(0.0, min(1.0, float(st['pa_box_scale'])))
    for k in COLOR_KEYS:
        if not re.fullmatch(r'#[0-9A-Fa-f]{6}([0-9A-Fa-f]{2})?', str(st[k]).strip()):
            st[k] = DEFAULT_STYLE[k] if k != 'caster_color' else st['text_color']
    return st


def skip_bank_set(style):
    return {b.strip().lower() for b in str(style.get('skip_banks', '')).replace(';', ',').split(',') if b.strip()}


def bank_of(clip_id):
    return str(clip_id or '').split('/', 1)[0].lower()


def pa_style(style):
    """Style of the PA-announcer slot: smaller glyphs, a lighter box, anchored to the bottom of its band (so it sits
    right above the commentary slot)."""
    k = style['pa_scale']
    return dict(style, font_px=style['font_px'] * k, outline_px=style['outline_px'] * k,
                shadow_px=style['shadow_px'] * k, box_radius_px=style['box_radius_px'] * k,
                box_opacity=style['box_opacity'] * style['pa_box_scale'], position='bottom',
                text_color=style['pa_text_color'])


def speaker_color(style, who):
    """Text colour of a commentary chunk spoken by who ('C' caster, 'A' analyst, None unknown)."""
    if style.get('speaker_colors'):
        if who == 'A':
            return style['analyst_color']
        if who == 'C':
            return style['caster_color']
    return style['text_color']


# ---------------------------------------------------------------------------------------------------------------
# splitting

_SENT_END = re.compile(r'[.!?…。]+["\')\]]*$')
_COMMA_END = re.compile(r'[,，;:·]["\')\]]*$')
# Korean connective endings that close a clause (…하고 / …하며 / …인데 / …지만 / …니까 / …면서 / …해서 …)
_CLAUSE_END = re.compile(r'(고|며|면서|는데|은데|인데|지만|니까|으니|어서|아서|해서|라서|면|도록|듯이|자마자)$')
_LATIN = re.compile(r'^[A-Za-z][A-Za-z.\'-]*$')


def _visible_len(s):
    return len(s.replace(' ', ''))


def _break_level(prev_word, next_word):
    """How good a chunk boundary after prev_word is: 3 sentence end, 2 comma, 1 clause ending, 0 plain space."""
    if _SENT_END.search(prev_word):
        return 3
    if _COMMA_END.search(prev_word):
        return 2
    if _CLAUSE_END.search(prev_word):
        return 1
    if _LATIN.match(prev_word.strip('"\'')) and _LATIN.match(next_word.strip('"\'')):
        return -1               # do not split a two-word English name ("Chase | McLaughlin") unless forced
    return 0


def split_chunks(text, fits, min_chars=5):
    """Split text into chunks that each satisfy fits(chunk) (e.g. 'wraps into at most 2 lines').

    Greedy from the front: the next chunk is the longest prefix that fits and ends at the best available boundary
    (sentence end > comma > clause ending > any space).  A boundary that would leave a tiny piece (< min_chars
    visible characters) on either side is only used when nothing better fits."""
    words = text.split()
    chunks = []
    while words:
        whole = ' '.join(words)
        if fits(whole):
            chunks.append(whole)
            break
        best = None             # (level, length, k)
        for k in range(1, len(words)):
            head = ' '.join(words[:k])
            if not fits(head):
                break
            lvl = _break_level(words[k - 1], words[k])
            tail_len = _visible_len(' '.join(words[k:]))
            if _visible_len(head) < min_chars or tail_len < min_chars:
                lvl -= 4
            key = (lvl, len(head))
            if best is None or key > best[:2]:
                best = (lvl, len(head), k)
        if best is None:
            # even the first word does not fit: hard-split it by characters
            w, cut = words[0], len(words[0])
            while cut > 1 and not fits(w[:cut]):
                cut -= 1
            chunks.append(w[:cut])
            words = ([w[cut:]] if w[cut:] else []) + words[1:]
            continue
        k = best[2]
        chunks.append(' '.join(words[:k]))
        words = words[k:]
    return chunks


def wrap_balanced(text, measure, width, max_lines=2):
    """Lines for one chunk: a single line if it fits, otherwise the break that makes the lines most even
    (bonus for breaking after punctuation).  More than two lines: greedy fill."""
    if measure(text) <= width:
        return [text]
    words = text.split()
    if max_lines >= 2 and len(words) >= 2:
        best = None
        for k in range(1, len(words)):
            a, b = ' '.join(words[:k]), ' '.join(words[k:])
            wa, wb = measure(a), measure(b)
            if wa > width or wb > width:
                continue
            cost = max(wa, wb) - (0.08 * width if _break_level(words[k - 1], words[k]) >= 2 else 0) \
                + (0.15 * width if _break_level(words[k - 1], words[k]) < 0 else 0)
            if best is None or cost < best[0]:
                best = (cost, [a, b])
        if best:
            return best[1]
    lines, cur = [], ''
    for w in words:
        trial = (cur + ' ' + w).strip()
        if cur and measure(trial) > width:
            lines.append(cur)
            cur = w
        else:
            cur = trial
    if cur:
        lines.append(cur)
    return lines


def chunk_fits(measure, width, max_lines):
    def fits(s):
        lines = wrap_balanced(s, measure, width, max_lines)
        return len(lines) <= max_lines and all(measure(ln) <= width for ln in lines)
    return fits


# ---------------------------------------------------------------------------------------------------------------
# speakers (CAP5): segs = [(t0, t1, 'C' | 'A'), ...] in clip seconds (kocap/speakers.py).  The Korean text has no
# timing of its own, so text positions are mapped to time proportionally to the speaking length of the characters
# (_speech_len) over the spoken part of the clip (first segment start .. last segment end).

def _speech_len(s):
    """Rough speaking time of a text piece in 'Hangul syllables': Latin letters (names, read out fast) count about
    half, digits a bit more than one, punctuation and spaces nothing."""
    n = 0.0
    for ch in s:
        if '\uac00' <= ch <= '\ud7a3':
            n += 1.0
        elif ch.isdigit():
            n += 1.2
        elif ch.isalpha():
            n += 0.45
    return n


def _spans(weights, t0, t1):
    tot = float(sum(weights)) or 1.0
    out, acc = [], 0.0
    for w in weights:
        out.append((t0 + (t1 - t0) * acc / tot, t0 + (t1 - t0) * (acc + w) / tot))
        acc += w
    return out


def _who(segs, a, b):
    """Speaker with the larger overlap with [a, b] (nearest segment when there is no overlap)."""
    ov = {'C': 0.0, 'A': 0.0}
    for s0, s1, w in segs:
        ov[w] += max(0.0, min(b, s1) - max(a, s0))
    if ov['C'] == ov['A'] == 0.0:
        m = (a + b) / 2
        return min(segs, key=lambda s: 0.0 if s[0] <= m <= s[1] else min(abs(m - s[0]), abs(m - s[1])))[2]
    return 'A' if ov['A'] > ov['C'] else 'C'


# first names of each booth: (caster, analyst).  "<analyst name>," inside a sentence means the caster is talking
# to the analyst, and the other way round (the Korean captions keep the names in English).
BOOTH_NAMES = {'tv': ('Brandon', 'Charles'), 'combine': ('Brandon', 'Charles'),
               'broadcast': ('Kate', 'Brock'), 'mg': ('Mike', 'Greg')}


def _vocative(words, names):
    """'C' / 'A' when the sentence addresses the other booth member by first name ("Greg, ..."), else None."""
    if not names:
        return None
    caster, analyst = names
    for w in words[:4]:
        w = w.strip('"\'(')
        if w == analyst + ',':
            return 'C'
        if w == caster + ',':
            return 'A'
    return None


def speaker_parts(text, segs, names=None):
    """Split text at the sentence ends where the speaker changes -> list of (text, speaker).
    Each sentence goes to the speaker with the larger overlap of its proportional time span, corrected by a
    vocative ("Greg, ..." is said by the caster); consecutive sentences of the same speaker stay together, and every
    chunk later laid out from a part keeps that part's speaker, so the colour never changes inside a sentence.
    A one-speaker clip -> [(text, its speaker)];  no segments -> [(text, None)]."""
    if not segs:
        return [(text, None)]
    words = text.split()
    whole = _who(segs, segs[0][0], segs[-1][1])
    if len({s[2] for s in segs}) < 2 or len(words) < 2:
        return [(text, whole)]
    sents, cur = [], []
    for i, w in enumerate(words):
        cur.append(w)
        if _SENT_END.search(w) and i < len(words) - 1:
            sents.append(cur)
            cur = []
    if cur:
        sents.append(cur)
    if len(sents) < 2:
        return [(text, _vocative(words, names) or whole)]
    spans = _spans([max(0.5, _speech_len(' '.join(s))) for s in sents], segs[0][0], segs[-1][1])
    parts = []
    for sent, (a, b) in zip(sents, spans):
        w = _vocative(sent, names) or _who(segs, a, b)
        if parts and parts[-1][1] == w:
            parts[-1][0].extend(sent)
        else:
            parts.append([list(sent), w])
    return [(' '.join(p), w) for p, w in parts]


def chunk_speakers(chunks, segs):
    """Speaker of each flat chunk: larger overlap of the chunk's proportional time span with the segments."""
    if not segs or not chunks:
        return [None] * len(chunks)
    spans = _spans([max(0.5, _speech_len(c)) for c in chunks], segs[0][0], segs[-1][1])
    return [_who(segs, a, b) for a, b in spans]


# ---------------------------------------------------------------------------------------------------------------
# timing

def schedule(chunks, start_s, end_s, commit_s, style):
    """When to show each chunk, in seconds after the caption arrives (= stream time commit_s).

    The utterance runs from start_s to end_s (stream seconds; end_s - start_s is the clip's catalog duration).
    Chunk i is due when the speech reaches it - boundaries are placed proportionally to the chunk lengths - but
    every chunk stays at least min_chunk_s + chars/read_cps, so a late commit compresses instead of skipping.
    Returns (show_at list, hide_at): hide_at = end of speech (or of the last chunk's minimum) + tail_s."""
    dur = max(0.3, float(end_s) - float(start_s))
    w = [_visible_len(c) + 2.0 for c in chunks]
    tot = sum(w)
    due, acc = [], 0.0
    for wi in w:
        due.append(start_s + dur * acc / tot - commit_s)
        acc += wi

    def min_show(c):
        return style['min_chunk_s'] + _visible_len(c) / max(1.0, style['read_cps']) * 0.5

    show = [0.0]
    for i in range(1, len(chunks)):
        show.append(max(due[i], show[-1] + min_show(chunks[i - 1])))
    speech_left = end_s - commit_s
    hide = max(speech_left, show[-1] + min_show(chunks[-1])) + style['tail_s']
    return show, min(hide, style['max_hold_s'] + show[-1])


def min_show(chunk, style):
    """Minimum time one chunk (flat text) stays on screen."""
    return style['min_chunk_s'] + _visible_len(chunk) / max(1.0, style['read_cps']) * 0.5


class SpeechMap:
    """Text position -> clip time.  Without pause info: linear over the whole clip (what schedule() does).  With the
    pause table row (voice0, voice1, [(centre, length), ...]): linear over the SPOKEN time only - the voiced span
    without its pauses - so a pause does not eat into the words around it.  snap() moves a time to the nearest pause
    centre (within snap_s) - the PA announcer drags words, so proportional time alone is often off by seconds."""

    def __init__(self, dur, pinfo=None, snap_s=0.5):
        self.snap_s = float(snap_s)
        self.v0, self.v1, self.pauses = 0.0, float(dur), []
        if pinfo:
            v0, v1, ps = pinfo
            ps = [(c, l) for c, l in ps if v0 + l / 2 <= c <= v1 - l / 2]
            spoken = (v1 - v0) - sum(l for _c, l in ps)
            if v1 - v0 >= 0.5 and spoken >= 0.4 * (v1 - v0):
                self.v0, self.v1, self.pauses = float(v0), float(v1), ps

    def at(self, frac):
        frac = max(0.0, min(1.0, frac))
        if not self.pauses:
            return self.v0 + (self.v1 - self.v0) * frac
        s = frac * ((self.v1 - self.v0) - sum(l for _c, l in self.pauses))
        t = self.v0
        for c, l in self.pauses:
            seg = (c - l / 2) - t
            if s <= seg:
                return t + s
            s -= seg
            t = c + l / 2
        return t + s

    def snap(self, x, lo=None, hi=None):
        """-> (time, snapped?)  nearest pause centre within snap_s of x (and inside [lo, hi]), else x."""
        best = None
        for c, l in self.pauses:
            if abs(c - x) > self.snap_s or (lo is not None and c < lo) or (hi is not None and c > hi):
                continue
            key = abs(c - x) - 0.5 * l
            if best is None or key < best[0]:
                best = (key, c)
        return (best[1], True) if best else (x, False)


def _split_point(text, min_chars=5):
    """Best place to cut one line of text in two: the best boundary (sentence end > comma > clause ending; a plain
    space or a two-word Latin name is never used) leaving at least min_chars visible characters on both sides; among
    equal levels the most even cut.  -> (head, tail) or None."""
    words = text.split()
    total = _visible_len(text)
    best = None
    for k in range(1, len(words)):
        lvl = _break_level(words[k - 1], words[k])
        head = ' '.join(words[:k])
        if lvl < 1 or _visible_len(head) < min_chars or total - _visible_len(head) < min_chars:
            continue
        key = (lvl, -abs(_visible_len(head) / max(1, total) - 0.5))
        if best is None or key > best[0]:
            best = (key, k)
    if best is None:
        return None
    return ' '.join(words[:best[1]]), ' '.join(words[best[1]:])


def split_single_chunks(chunks, start_s, end_s, style, pinfo=None, lane=None):
    """CAP8 extension: a one-line chunk whose speech lasts at least line_reveal_min_s and that has a good cut inside
    becomes a two-line chunk [head, tail] (both parts fit the line: they are pieces of a line that fits).  Speech time of
    a chunk comes from the same SpeechMap / weights as schedule_reveal.  -> (new chunks, set of split chunk indexes);
    the caller turns a split chunk back into one line when schedule_reveal finds no reveal time for it."""
    flat = [' '.join(c) for c in chunks]
    dur = max(0.3, float(end_s) - float(start_s))
    smap = SpeechMap(dur, pinfo, style.get('pa_pause_snap_s' if lane == 'pa' else 'pause_snap_s', 0.5))
    w = [_visible_len(c) + 2.0 for c in flat]
    tot = sum(w)
    out, done, acc = [], set(), 0.0
    for i, c in enumerate(chunks):
        x0, x1 = smap.at(acc / tot), smap.at((acc + w[i]) / tot)
        acc += w[i]
        sp = _split_point(flat[i]) if len(c) == 1 and x1 - x0 >= style.get('line_reveal_min_s', 3.0) else None
        if sp:
            out.append(list(sp))
            done.add(i)
        else:
            out.append(c)
    return out, done


def schedule_reveal(chunks, start_s, end_s, commit_s, style, pinfo=None, lane=None):
    """schedule() for the line-by-line reveal (CAP8).  chunks: list of chunks, each a list of display lines.
    -> (show_at, reveal_at, hide_at): show_at / hide_at as in schedule(); reveal_at[i] = when the second line of a
    two-line chunk i is added (None = the chunk is shown whole at show_at[i]).
    The first line stays at least min_show(first line) alone, the second line at least ~0.8 s before the next chunk /
    the end of the speech; a chunk whose speech is shorter than line_reveal_min_s, or whose second line is already
    due on arrival (late commit), is shown whole.  pinfo = pause table row -> speech-aware times (SpeechMap);
    lane 'pa' uses pa_pause_snap_s as the snap distance, any other pause_snap_s."""
    flat = [' '.join(c) for c in chunks]
    dur = max(0.3, float(end_s) - float(start_s))
    smap = SpeechMap(dur, pinfo, style.get('pa_pause_snap_s' if lane == 'pa' else 'pause_snap_s', 0.5))
    late = float(commit_s) - float(start_s)
    w = [_visible_len(c) + 2.0 for c in flat]
    tot = sum(w)
    pos, acc = [], 0.0
    for wi in w:
        pos.append(acc)
        acc += wi
    xs = []
    for i in range(len(flat)):
        x = smap.at(pos[i] / tot)
        if i and style.get('pause_chunk_snap') and smap.pauses:
            x = smap.snap(x, lo=xs[-1] + 0.5)[0]
        xs.append(x)
    show = [0.0]
    for i in range(1, len(flat)):
        show.append(max(xs[i] - late, show[-1] + min_show(flat[i - 1], style)))
    speech_left = end_s - commit_s
    hide = max(speech_left, show[-1] + min_show(flat[-1], style)) + style['tail_s']
    hide = min(hide, style['max_hold_s'] + show[-1])
    reveal = [None] * len(flat)
    for i, lines in enumerate(chunks):
        if len(lines) != 2:
            continue
        x0 = xs[i]
        x1 = xs[i + 1] if i + 1 < len(xs) else smap.at(1.0)
        if x1 - x0 < style.get('line_reveal_min_s', 3.0):
            continue
        x2 = smap.at((pos[i] + _visible_len(lines[0]) + 1.0) / tot)
        x2 = smap.snap(x2, lo=x0 + 0.4, hi=x1 - 0.4)[0]
        r = x2 - late
        limit = show[i + 1] if i + 1 < len(flat) else min(hide, max(speech_left, show[i] + min_show(flat[i], style)))
        lower = show[i] + min_show(lines[0], style)
        upper = limit - max(0.8, 0.6 * min_show(lines[1], style))
        if r <= show[i] + 0.3 or lower > upper:
            continue
        reveal[i] = min(max(r, lower), upper)
    return show, reveal, hide


# ---------------------------------------------------------------------------------------------------------------
# one caption slot with a waiting queue (Qt-free; the overlay owns two of them: commentary and PA announcer)

class Lane:
    """One caption slot.  A new caption for a slot that is still showing one is queued, not painted over it:
    the current caption is replaced once its last chunk has been on screen for min(minimum chunk time, protect_cap_s)
    (every earlier chunk already got its minimum through schedule()).  Waiting is bounded, because a new caption in
    the same slot usually means the game cut the old line off (an interrupted 20 s line must not hold the screen):
      * a queued caption waits at most queue_cut_s for the current one (which it then cuts), and never cuts a
        caption that has been visible for less than min_visible_s;
      * a queued caption that waited queue_max_wait_s or more is skipped when a newer one waits behind it;
      * the newest one is still shown when it waited longer, as long as its speech is still going on
        (its chunks are scheduled from the speech position then, so they catch up);  otherwise it is skipped.
    layout(text) -> list of chunks (each a list of lines), for this slot's font and width.
    Times are time.monotonic() seconds (passed in, so tests can use a virtual clock)."""

    def __init__(self, name, layout):
        self.name, self.layout = name, layout
        self.cur = None             # item being shown
        self.queue = []
        self.lines = []
        self.stats = {'shown': 0, 'queued': 0, 'skipped_stale': 0, 'skipped_ended': 0, 'cut_by_wait': 0}
        self.events = []            # (kind, clip_id, detail) since the last drain (for logging)

    # -- internals
    def _note(self, kind, item, detail=''):
        self.events.append((kind, item['ev'].get('clip_id', '?'), detail))

    @staticmethod
    def _span(item):
        """-> (start_s, end_s) of the utterance in stream seconds"""
        ev = item['ev']
        start_s, end_s = float(ev.get('start_s', 0.0)), float(ev.get('end_s', 0.0))
        if ev.get('duration_s'):
            end_s = max(end_s, start_s + float(ev['duration_s']))
        if end_s <= start_s:
            end_s = start_s + max(1.5, len(item['text']) / 7.0)
        return start_s, end_s

    def _schedule(self, item, style):
        ev = item['ev']
        segs = ev.get('spk_segs')
        names = BOOTH_NAMES.get(str(ev.get('clip_id', '')).split('/')[0])
        chunks, spk = [], []
        for part, who in speaker_parts(item['text'], segs, names):     # CAP7: chunks inherit their sentence's speaker
            got = self.layout(part)
            chunks += got
            spk += [who] * len(got)
        item['chunks'] = chunks
        start_s, end_s = self._span(item)
        flat = [' '.join(c) for c in item['chunks']]
        item['spk'] = spk
        if item['style'].get('line_reveal'):          # CAP8: second line of a two-line chunk added when it is spoken
            orig, ch, split = item['chunks'], item['chunks'], set()
            if item['style'].get('line_reveal_split_single'):       # CAP8b: long one-line chunk -> two lines
                ch, split = split_single_chunks(orig, start_s, end_s, item['style'], ev.get('pause_info'), self.name)
            item['show_at'], item['reveal_at'], hide = schedule_reveal(
                ch, start_s, end_s, item['commit_eff'], item['style'], ev.get('pause_info'), self.name)
            split = {i for i in split if item['reveal_at'][i] is not None}     # no reveal time -> stays one line
            item['chunks'] = [c if i in split or i not in range(len(orig)) or len(orig[i]) != 1 else orig[i]
                              for i, c in enumerate(ch)]
            item['split'] = split
        else:
            item['show_at'], hide = schedule(flat, start_s, end_s, item['commit_eff'], item['style'])
            item['reveal_at'] = None
        item['hide_at'] = item['t0'] + hide
        item['yield_at'] = min(item['hide_at'], item['t0'] + item['show_at'][-1]
                               + min(min_show(flat[-1], item['style']), item['style']['protect_cap_s']))
        item['dur'], item['late'], item['hold'] = end_s - start_s, item['commit_eff'] - start_s, hide

    def _start(self, item, now, style):
        ev = item['ev']
        item['t0'], item['style'] = now, style
        item['commit_eff'] = float(ev.get('commit_s', ev.get('end_s', 0.0))) + (now - item['arr'])
        self._schedule(item, style)
        item['idx'], item['nvis'] = -1, 0
        self.cur = item
        self.stats['shown'] += 1
        self._note('display', item, f"chunks={len(item['chunks'])} wait={now - item['arr']:.2f}s dur={item['dur']:.1f}s "
                   f"hold={item['hold']:.1f}s at={','.join(f'{t:.1f}' for t in item['show_at'])} "
                   f"speaker={'/'.join(s or '-' for s in item['spk'])}"
                   + (f" reveal={','.join('-' if t is None else f'{t:.1f}' for t in item['reveal_at'])}"
                      f"{' pauses' if ev.get('pause_info') else ''}"
                      f"{' split=' + ','.join(str(i) for i in sorted(item['split'])) if item.get('split') else ''}"
                      if item.get('reveal_at') is not None else ''))

    def _may_promote(self, now, style):
        cur = self.cur
        if cur is None or now >= cur['yield_at']:
            return True
        if now - self.queue[0]['arr'] >= style['queue_cut_s'] and now - cur['t0'] >= style['min_visible_s']:
            self.stats['cut_by_wait'] += 1
            self._note('cut: queued caption waited', self.queue[0], f"{now - self.queue[0]['arr']:.2f}s, "
                       f"old {cur['ev'].get('clip_id', '?')} visible {now - cur['t0']:.2f}s")
            return True
        return False

    def _promote(self, now, style):
        q, mx = self.queue, style['queue_max_wait_s']
        while q:
            it = q.pop(0)
            waited = now - it['arr']
            if q and waited >= mx:
                self.stats['skipped_stale'] += 1
                self._note('skipped: stale in queue', it, f'waited {waited:.2f}s, newer one waits behind it')
                continue
            if not q and waited > mx and now > it['speech_end_wall']:
                self.stats['skipped_ended'] += 1
                self._note('skipped: speech already over', it, f'waited {waited:.2f}s')
                continue
            self._start(it, now, style)
            return

    # -- public
    def offer(self, ev, now, style):
        text = ' '.join(str(ev.get('ko') or '').split())
        if not text:
            return
        item = {'ev': ev, 'text': text, 'arr': now, 'style': style}
        item['speech_end_wall'] = now + (self._span(item)[1] - float(ev.get('commit_s', ev.get('end_s', 0.0))))
        if self.cur is None and not self.queue:
            self._start(item, now, style)
        else:
            if self.cur is not None and now < self.cur['yield_at'] or self.queue:
                self.stats['queued'] += 1
                self._note('queued', item, f"behind {self.cur['ev'].get('clip_id', '?') if self.cur else '-'}"
                           f" ({len(self.queue)} waiting)")
            self.queue.append(item)
        self.tick(now, style)

    def tick(self, now, style):
        """-> True when what is on screen changed (new chunk, replaced, cleared)."""
        changed = False
        if self.cur is not None and now >= self.cur['hide_at']:
            self.cur, self.lines, changed = None, [], True
        if self.queue and self._may_promote(now, style):
            self.cur, self.lines, changed = None, [], True
            self._promote(now, style)
        if self.cur is not None:
            el = now - self.cur['t0']
            i = 0
            for k, t in enumerate(self.cur['show_at']):
                if el >= t:
                    i = k
            i = min(i, len(self.cur['chunks']) - 1)
            nv = len(self.cur['chunks'][i])
            ra = self.cur.get('reveal_at')
            if ra is not None and ra[i] is not None and el < ra[i]:
                nv = 1                          # CAP8: only the first line until the second one is spoken
            if i != self.cur['idx'] or nv != self.cur.get('nvis') or changed:
                self.cur['idx'], self.cur['nvis'] = i, nv
                self.lines = self.cur['chunks'][i][:nv]
                changed = True
        return changed

    def relayout(self, now):
        """Style / font changed: re-flow the caption being shown, keep its timing origin."""
        if self.cur is not None:
            self._schedule(self.cur, self.cur['style'])
            self.cur['idx'], self.cur['nvis'] = -1, 0

    def clear(self):
        self.cur, self.queue, self.lines = None, [], []

    @property
    def box_lines(self):
        """All lines of the chunk on screen (the box is sized for these even while only the first line is shown)."""
        c = self.cur
        if c is None or not self.lines or c.get('idx', -1) < 0:
            return self.lines
        return c['chunks'][c['idx']]

    @property
    def speaker(self):
        """'C' / 'A' / None: speaker of the chunk on screen (CAP5)."""
        c = self.cur
        if c is None or c.get('idx', -1) < 0:
            return None
        sp = c.get('spk') or []
        return sp[c['idx']] if c['idx'] < len(sp) else None

    @property
    def active(self):
        return self.cur is not None or bool(self.queue)

    def drain_events(self):
        ev, self.events = self.events, []
        return ev
