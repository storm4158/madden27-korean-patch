"""UI-free caption engine: audio blocks in (queue), caption callbacks out.  Merge point for other apps
(e.g. the OCR overlay): create CaptionEngine, feed it with LoopbackCapture, and render on_caption yourself.

Two paths feed the same caption stream (2026-12-16):
  acoustic  matcher.StreamMatcher (spectral match with the catalog; fast, ~0.5 s after a line starts when it is sure)
  text      asr.AsrClient (Whisper in a child process) -> asrmatch.TextMatcher (recognised words aligned with the
            catalog transcripts); catches the lines the game mix hides from the acoustic path, ~2-3 s after they start
Each audio region is captioned once: a caption from either path blocks the other for that region.
Params.asr = False (or no STT python / model) runs the acoustic path alone, exactly as before.
"""
import logging
import queue
import threading
import time

import numpy as np

from .catalog import KoTable, text_key
from .index import Index
from .matcher import Params, StreamMatcher

log = logging.getLogger('kocap')


class CaptionEngine(threading.Thread):
    """on_caption(dict) receives events with added keys: ko (str or None), en (STT English or ''), delay_s."""

    def __init__(self, index_path, ko_paths=(), params=None, on_caption=None, on_status=None, asr=None):
        super().__init__(daemon=True, name='caption-engine')
        self.index = Index(index_path)
        self.ko = KoTable(ko_paths)
        self.params = params or Params()
        self.on_caption, self.on_status = on_caption, on_status
        self.queue = queue.Queue(maxsize=600)       # 60 s of 100 ms blocks
        self.stop_event = threading.Event()
        self.paused = False
        self._ko_check = 0.0
        self.matcher = StreamMatcher(self.index, self.params, caption_key=self._caption_key, on_event=self._event)
        self.matcher.prefix_fn = self._common_prefix
        self.audio_s = 0.0
        self.t_start = time.monotonic()
        # text path (speech recognition); asr: None = start the default AsrClient if Params.asr, or an object with
        # feed/poll/close (e.g. asr.RecordedAsr for replays), or False = off
        self.asr, self.text = None, None
        if asr is None and getattr(self.params, 'asr', False):
            from .asr import AsrClient
            asr = AsrClient(step=self.params.asr_step, win=self.params.asr_win,
                            compute=getattr(self.params, 'asr_compute', 'float16'))
        if asr:
            from .asrmatch import TextIndex, TextMatcher
            self.text = TextMatcher(TextIndex(self.index, log=log.info), self._caption_key, is_covered=self._covered_s)
            self.asr = asr

    def _covered_s(self, start_s, end_s):
        """True if an acoustic or text caption already covers (a good part of) this region."""
        a, b = int(start_s * 100), int(end_s * 100)
        return any(min(y, b) - max(x, a) > 0.3 * min(b - a, y - x) for x, y in self.matcher.spans)

    def _text_events(self):
        m = self.matcher
        now = (m.newest + 1) / 100.0
        for a, t, words, dt in self.asr.poll(self.audio_s):
            for d in self.text.update(a, t, words):
                if self._covered_s(d['start_s'], d['start_s'] + 1.0):
                    continue
                clip = d['clip']
                st, en = int(d['start_s'] * 100), int(d['end_s'] * 100)
                m.spans.append((st, st + int(m.ix.lens[clip])))
                m.spans = m.spans[-50:]
                ev = {'clip': clip, 'clip_id': m.ix.clip_ids[clip], 'start_s': d['start_s'], 'commit_s': max(now, t),
                      'end_s': d['end_s'], 'score': float(d['cov']), 'margin': float(d['matched'] - d['rival']),
                      'chain': d['start_s'] - m.last_event_end <= m.p.chain_gap, 'src': 'asr'}
                m.last_event_end = max(m.last_event_end, d['end_s'])
                m.events.append(ev)
                self._event(ev)

    def _caption_key(self, clip):
        """Clips with the same Korean text, the same English transcript or the same audio (duplicate group) are
        interchangeable and never compete with each other."""
        if getattr(self.params, 'key_by_english', False):
            en = text_key(self.index.stt[clip]) if clip < len(self.index.stt) else ''
            if en:
                return hash(('en', en))
        ko = self.ko.get(self.index.clip_ids[clip])
        if ko:
            return hash(('ko', ko))
        en = text_key(self.index.stt[clip]) if clip < len(self.index.stt) else ''
        return hash(('en', en)) if en else int(self.index.dup[clip])

    def _common_prefix(self, clips, min_chars=4):
        """Common leading words of the Korean captions of competing clips (e.g. a template that differs only in a
        number at the end).  None unless every clip has Korean text and the shared part is long enough."""
        texts = [self.ko.get(self.index.clip_ids[c]) for c in clips]
        if not texts or any(not t for t in texts):
            return None
        words = [t.split() for t in texts]
        common = []
        for parts in zip(*words):
            if all(w == parts[0] for w in parts):
                common.append(parts[0])
            else:
                break
        pre = ' '.join(common)
        return pre if len(pre) >= min_chars and len(common) < min(len(w) for w in words) else None

    def stop(self):
        self.stop_event.set()
        if self.asr is not None:
            self.asr.close()

    def add_text_candidates(self, cands):
        """Fusion hook for an external text path (e.g. streaming ASR).  cands: iterable of dicts with
        'clips' (clip ids or index ints: one line or one template group), 'start_s' (stream time of the line start)
        and optional 'until_s' (hint expiry).  The acoustic matcher then accepts one of those clips at the lower
        Params.t_hint score, and the clips stop competing with each other; nothing is captioned without audio
        agreement.  Call from the engine thread (or between push() calls in a replay)."""
        ix = self.matcher.ix
        for c in cands:
            clips = [ix.id_of[x] if isinstance(x, str) else int(x) for x in c['clips'] if not isinstance(x, str) or x in ix.id_of]
            if clips and not self._covered_s(c['start_s'], c['start_s'] + 1.0):
                self.matcher.hint(clips, c['start_s'], c.get('until_s'))

    def _event(self, ev):
        cid = ev['clip_id']
        ev['ko'] = self.ko.get(cid)
        ev['en'] = self.index.stt[ev['clip']] if ev['clip'] < len(self.index.stt) else ''
        ev['delay_s'] = ev['commit_s'] - ev['start_s']
        if ev.get('provisional'):
            ev['ko'] = ev['provisional']
        elif self.text is not None and ev.get('src') != 'asr':
            self.text.add_active(ev['clip'], ev['start_s'], ev['commit_s'])   # its words are not captioned again
        log.info('caption %s score=%.3f margin=%.3f start=%.2f commit=%.2f src=%s ko=%s en=%s', cid, ev['score'],
                 ev['margin'], ev['start_s'], ev['commit_s'], ev.get('src', 'ac'), ev['ko'] or '-', ev['en'] or '-')
        if self.on_caption and not self.paused:
            self.on_caption(ev)

    def push(self, x):
        """Process one block of 16 kHz audio (both paths).  run() calls this; replays may call it directly."""
        self.audio_s += len(x) / 16000
        self.matcher.push(x)
        if self.asr is not None:
            self.asr.feed(x)
            self._text_events()

    def run(self):
        last_report = time.monotonic()
        if self.asr is not None and hasattr(self.asr, 'start'):
            self.asr.start()
        while not self.stop_event.is_set():
            try:
                _t, x = self.queue.get(timeout=0.2)
            except queue.Empty:
                continue
            # catch up in one go if we fell behind
            parts = [x]
            while not self.queue.empty() and len(parts) < 20:
                parts.append(self.queue.get_nowait()[1])
            x = np.concatenate(parts)
            self.push(x)
            now = time.monotonic()
            if now - self._ko_check > 5:
                self._ko_check = now
                if self.ko.reload():
                    log.info('Korean table reloaded: %d rows', len(self.ko))
            if self.on_status and now - last_report > 10:
                last_report = now
                cpu = self.matcher.cpu / max(1e-6, self.audio_s)
                msg = f'듣는 중 · 후보 {int(self.matcher.alive.sum())} · CPU {cpu * 100:.1f}% (한 코어 기준)'
                if self.asr is not None:
                    a = self.asr
                    msg += (f' · 음성인식 {a.calls}회 GPU {100 * a.busy_s / max(1e-6, self.audio_s):.1f}%'
                            f' VRAM {getattr(a, "vram_mb", None)}MB'
                            if getattr(a, 'ok', False) else ' · 음성인식 꺼짐')
                self.on_status(msg)
