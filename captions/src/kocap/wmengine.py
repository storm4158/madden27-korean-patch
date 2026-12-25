"""Caption engine with the ID-marker (watermark) path, 2026-12-16.

Queue items: (t_monotonic, x16k, (rate, mono_hi)) from capture.LoopbackCapture / FileReplay (this copy).
CAP3 (2026-12-16, real game 22:03: acoustic path ~52 s behind, 1-corrected reads waited 58 s, ~9 s of capture lost):
x16k may be None (the engine thread resamples); the acoustic path drops its backlog when it is > skip_lag_s (2 s)
behind and keeps its clock aligned with the marker path (StreamMatcher.skip); a 1-corrected read waits at most
wm1_wall_s (3 s, wall clock) for acoustic agreement; loss / lag numbers go into the 10 s status line.
engine.queue splits them: the hi-rate block goes to the marker thread ('wm-detector'), the 16 kHz block to the engine
thread (acoustic matcher, in chunks of >= matcher_block_s = 30 ms as before).  The marker thread decodes and posts a
clean-decode caption at once, so it never waits for a slow matcher step; the matcher-side bookkeeping of that caption
(spans, committed slot) is applied by the engine thread before its next matcher step.  Offline tests call feed(),
which does the same synchronously.

Decision rule
  clean decode (0 corrected symbols)  -> caption at once: clip_id from wm_ids.tsv, Korean from the ko tables, timing
                                         from the clip's full duration (durations.py), start = marker - first_voiced
  1 symbol corrected                  -> the clip is put on the acoustic matcher's track list at the marker position;
                                         caption only when the matcher agrees - that clip (or one with the same
                                         caption) aligned within wm1_align_s, score >= 0.62 after 15 frames (or the
                                         whole clip if shorter), no other candidate on that line better by > 0.03 -
                                         or when a clean decode of the same marker follows; dropped after wm1_wait_s.
                                         Inside a region that already has a caption the matcher does not track new
                                         candidates, so a 1-corrected read there needs a clean decode (test: a forced
                                         acoustic check there let one false read through, 2026-12-16).
                                         A 1-corrected read within +-1.5 s of an EXACT decode of another ID (before or
                                         after; marker builder's test: 8 wrong IDs, all next to an exact decode, 5
                                         within 112 ms, 3 at 1.0-1.3 s) is discarded: on arrival if the exact decode
                                         came first, and while pending if it comes later.  Only an acoustic
                                         confirmation already given stays (it needs the matching audio).
  anything else / ID not in the table -> ignored

A9 (2026-12-18): MARKER-ONLY mode is the default (WmParams.acoustic = False; --acoustic or --wm-params
'{"acoustic": true}' brings the old acoustic path back).  The acoustic index is not loaded and no matcher runs (CPU), the
engine thread only does housekeeping, and nothing is captioned with src=ac (real game 12-18 10:46: the EA logo sound
was captioned as "71야드." by the acoustic path).  1-corrected reads are confirmed by context instead of by the matcher:
  booth crews (crew_groups: tv, broadcast, mg, combine, host, draft, studio; one crew per game, the crew changes only
  between games) -> the newest CLEAN commentary caption is of the same crew and at most wm1_recent_s (120 s) old
  other banks (pa, cadence, pchat ...) -> a CLEAN caption of the same bank at most wm1_recent_s old
  and the audio level over the first wm1_level_s of the line >= wm1_min_db (-55 dBFS; real speech >= -46 dBFS in the
  recordings), so a read out of (near) silence is never shown.
A read that passes is held wm1_hold_s (0.4 s of stream time) and then captioned - a later exact decode of another ID
within that time still discards it (near-exact rule), a clean decode of the same marker captions it at once
('clean-after-1').  A read that fails waits wm1_wait_s for a clean decode of the same marker, else it is dropped.
captions.log history 12-16..12-18 (shown banks): all 8 acoustic-confirmed lines kept, the 12-17 21:46 false
"tresume_game_intro" read (tv crew 570 s earlier, broadcast crew playing) blocked, 17 of 18 reads the matcher could not
confirm now shown (post-play PA lines, crew lines in context), 1 dropped (tv read during a broadcast game).
2026-12-23 (marker-only mode)
  near-exact rule: a 1-corrected read within 1.5 s of an exact read of another ID is now captioned after all when it was
  decoded on >= near1_hits (2) hops with a confidence >= near1_conf (3.5 dB), no exact read of another ID is within
  near1_gap_s (0.125 s), its bank is a booth crew or the PA, and the context rule above passes.  Tests with markers whose
  IDs are known (two / three marked recordings laid over each other, 14 mixes): 716 such reads, 574 right / 142 wrong;
  the rule passes 228 right / 0 wrong.  --wm-params '{"near1": false}' = old behaviour.  Held / dropped lines are logged
  with their hits and confidence.
  breaks: (0, reason) instead of (rate, block) = the capture was interrupted (device change / loss).  The detector starts
  afresh, waiting 1-corrected reads are dropped, and the stream clock jumps by the real gap (>= 2 s), so nothing before
  the break can match anything after it.  A caption on the screen stays until its planned end (its timing comes from the
  clip length; the game goes on speaking while the device is re-opened).
  errors in the marker thread: new detector and on; repeated errors within fail_window_s wait 0.5 s .. 30 s in between.
  blocks may be [n, 2] (5.1 / 7.1 devices, capture.downmix): one detector per column, results merged by ID.
Overlap rules (one caption per spoken line)
  marker -> acoustic: the marker caption's whole span (full clip length) goes into matcher.spans, so the acoustic and
                      text paths do not caption that region again (also no provisional prefix captions there)
  acoustic -> marker: a marker caption is skipped when an acoustic caption is already on the same line: the same
                      caption (clip or Korean text) starting inside the marker clip's span (or < wm_pre_s before
                      it), or any caption starting within wm_same_s (0.3 s) of the marker clip's start.  (The
                      acoustic path needs >= 0.25 s of a line, the marker 0.12 s, so this is rare.)
  marker -> marker:   repeated hits of one marker are merged in the detector; the same wm_id again within 1.5 s is
                      ignored; a different marker is always a new line (the game is playing it).
"""
import collections
import logging
import queue
import threading
import time

import numpy as np

from .catalog import KoTable
from .engine import CaptionEngine
from .matcher import FPS
from .wmdetect import WmDetector, WmTable

log = logging.getLogger('kocap')


class WmParams:
    def __init__(self, **kw):
        self.enabled = True
        self.wm1_score = 0.62        # matcher score needed to confirm a 1-corrected decode (= Params.t_hint)
        self.wm1_rival = 0.03        # ... and no other caption's candidate on that line better by more than this
        self.wm1_heard = 15          # ... after at least this many tracked frames
        self.wm1_align_s = 0.15      # candidate start vs marker clip start
        self.wm1_wait_s = 1.5        # give up after this long past the marker
        self.near_exact_s = 1.5      # 1-corrected decodes within this of an exact decode of another ID are discarded
        self.wm_pre_s = 0.5          # same caption starting up to this much before the marker clip start = same line
        self.wm_same_s = 0.3         # any acoustic caption starting this close to the marker clip start = same line
        self.matcher_block_s = 0.03
        self.dom = 1.5
        # CAP3 (2026-12-16 real game: the acoustic path fell ~52 s behind, 1-corrected reads waited 58 s)
        self.wm1_wall_s = 3.0        # a 1-corrected read waits at most this long (wall clock) for acoustic agreement
        self.skip_lag_s = 2.0        # acoustic path more than this behind real time -> drop the backlog
        self.skip_keep_s = 0.3       # ... except the newest this-much (the matcher restarts on fresh audio)
        self.max_batch_s = 0.5       # backlog is matched in chunks of up to this much (fewer, larger matcher steps)
        # A9 (2026-12-18): marker-only mode (default) and its context rule for 1-corrected reads
        self.acoustic = False        # True = old acoustic path (index + matcher, src=ac captions, acoustic agreement)
        self.wm1_recent_s = 120.0    # a 1-corrected read needs a clean caption of its crew / bank this recent
        self.wm1_hold_s = 0.4        # a passing read is captioned this long after its marker (near-exact check)
        self.wm1_min_db = -55.0      # ... and the audio over its first wm1_level_s at least this loud (dBFS)
        self.wm1_level_s = 0.12
        # 2026-12-23: 1-corrected reads next to an exact read of another ID (see the module doc)
        self.near1 = True
        self.near1_hits = 2
        self.near1_conf = 3.5
        self.near1_gap_s = 0.125
        self.fail_window_s = 120.0   # marker-thread errors within this time count as repeated
        self.crew_groups = ('tv', 'broadcast', 'mg', 'combine', 'host', 'draft', 'studio')
        for k, v in kw.items():
            if not hasattr(self, k):
                raise TypeError(f'unknown wm param {k}')
            setattr(self, k, v)


def _dur(x16, hi):
    if x16 is not None:
        return len(x16) / 16000.0
    return len(hi[1]) / float(hi[0]) if hi is not None and hi[0] else 0.0


class _SplitQueue:
    """What capture/replay write into: (t, x16, hi) -> marker queue gets (t, rate, x) first, engine queue gets
    (t, x16, hi-or-None, lost_before_s): when x16 is None (CAP3 capture) the engine thread resamples hi itself.  A
    block the engine queue cannot take is counted as lost for the acoustic path and reported with the next block that
    gets in (lost_before_s), so the engine skips exactly that much and its clock stays aligned with the marker path;
    queue.Full is still raised to the caller (capture counts overruns)."""

    def __init__(self, inner, wmq, engine):
        self.inner, self.wmq, self.engine = inner, wmq, engine
        self.wm_drops = 0

    def _hi(self, item):
        hi = item[2] if len(item) > 2 else None
        if hi is not None and self.engine.wp.enabled:
            try:
                self.wmq.put_nowait((item[0], hi[0], hi[1]))
            except queue.Full:
                self.wm_drops += 1
                if not hi[0]:                    # a break must not get lost: the marker thread checks this flag
                    self.engine._break_due = str(hi[1])
        return (item[0], item[1], hi if item[1] is None else None)

    def _put(self, item, fn):
        t, x16, hi = self._hi(item)
        if self.engine.matcher is None:        # A9 marker-only: the engine thread takes no audio
            return
        if hi is not None and not hi[0]:       # break (capture re-opened): only the marker path needs it
            return
        try:
            fn((t, x16, hi, self.engine._lost16_s))     # 4th field: audio lost just before this block
        except queue.Full:
            self.engine._lost16_s += _dur(x16, hi)
            raise
        self.engine._lost16_s = 0.0

    def put(self, item, block=True, timeout=None):
        self._put(item, lambda it: self.inner.put(it, block, timeout))

    def put_nowait(self, item):
        self._put(item, self.inner.put_nowait)

    def qsize(self):
        return self.inner.qsize()

    def get(self, block=True, timeout=None):
        return self.inner.get(block, timeout)

    def get_nowait(self):
        return self.inner.get_nowait()

    def empty(self):
        return self.inner.empty()


class WmCaptionEngine(CaptionEngine):
    def __init__(self, index_path, ko_paths=(), params=None, on_caption=None, on_status=None, asr=None,
                 wm_ids=None, wm_params=None, durations=None, on_wm=None):
        wp = wm_params or WmParams()
        if wp.acoustic or not wp.enabled:
            super().__init__(index_path, ko_paths, params, on_caption, on_status, asr)
        else:                                    # A9 marker-only: no index, no matcher, no text path
            threading.Thread.__init__(self, daemon=True, name='caption-engine')
            self.index, self.matcher, self.asr, self.text = None, None, None, None
            self.ko = KoTable(ko_paths)
            self.params = params
            self.on_caption, self.on_status = on_caption, on_status
            self.queue = queue.Queue(maxsize=600)
            self.stop_event = threading.Event()
            self.paused = False
            self._ko_check = 0.0
            self.audio_s = 0.0
            self.t_start = time.monotonic()
        self.wp = wp
        self.wmt = WmTable(wm_ids) if wm_ids else None
        self.durations = durations
        self.on_wm = on_wm                       # raw detections (tests / logging)
        self.det = None                          # detector of the (first) signal; None = make a new one
        self.dets = []                           # one per signal (2 on devices with more than two channels)
        self.det_rate = None
        self.det_t0 = 0.0                        # stream time at which the current detectors started
        self.wm_state = 'ok'                     # 'ok' / 'error' (marker thread keeps failing) / 'rate' (< 40 kHz)
        self.breaks = 0
        self._break_due = None
        self._gap_from = None                    # (time of the last block before a break,) until audio comes again
        self._fails = collections.deque(maxlen=32)   # times of recent marker-thread errors
        self.wm_fail_total = 0
        self._ok_since = None
        self.hi_s = 0.0                          # hi-rate stream time pushed to the detector
        self.wm_cpu = 0.0
        self.pending = []                        # 1-corrected decodes waiting for acoustic agreement
        self.wm_done = []                        # (wm_id, marker_s) committed or settled
        self.exact = collections.deque(maxlen=64)   # (wm_id, marker_s) of every exact decode (in the table or not)
        self.wm_stats = {'decodes': 0, 'unknown': 0, 'committed0': 0, 'committed1': 0, 'pending1': 0,
                         'dropped1': 0, 'suppressed': 0, 'dup': 0, 'shifted': 0, 'near_exact': 0}
        self._p16, self._p16n = [], 0
        self._block_t = None                     # enqueue time of the block being processed (engine thread)
        self._hi_block_t = None                  # ... (marker thread)
        self._blk_end = 0.0
        self._lk = threading.RLock()             # marker bookkeeping (pending, wm_done, stats)
        self._deferred = collections.deque()     # matcher-side updates for the engine thread
        # CAP3: acoustic-path load control and its numbers (status line / final stats)
        self._rs16 = None                        # engine-thread resampler (capture sends hi-rate blocks only)
        self._lost16_s = 0.0                     # audio the engine queue could not take (queue full), not yet skipped
        self.ac_lag_s = 0.0                      # age of the newest block the matcher has processed
        self.ac_lag_max_s = 0.0
        self.skipped_s, self.skips = 0.0, 0
        self.capture = None                      # LoopbackCapture / FileReplay (for its loss counters)
        self._live = False                       # run() (threads, real time) vs offline feed()
        self.wm_stats['wall_expired1'] = 0
        # A9: context rule state (marker thread, under _lk)
        self.wm_stats.update(rule1_pass=0, rule1_fail=0, near1_pass=0)
        self.near = []                           # 1-corrected reads next to an exact read of another ID, held
        self._lvl = collections.deque(maxlen=3000)   # (t0, t1, mean power) of recent hi-rate blocks (stream s)
        self._crew = None                        # (group, start_s) of the newest clean booth-crew caption
        self._bank_t = {}                        # group -> start_s of its newest clean caption
        self._last_end = 0.0                     # end of the newest marker caption (marker-only 'chain' flag)
        self.wm_q = queue.Queue(maxsize=3000)
        self.queue = _SplitQueue(self.queue, self.wm_q, self)
        self._wm_thread = None
        if self.wmt is not None:
            log.info('wm table %s: %d ids', wm_ids, len(self.wmt))

    # ------------------------------------------------------------ helpers
    def _now_s(self):
        return (self.matcher.newest + 1) / FPS

    def _lookup(self, wm_id):
        ents = self.wmt.get(wm_id) if self.wmt is not None else None
        if not ents:
            return None
        for e in ents:                           # prefer an entry with Korean text
            if self.ko.get(e[0]):
                return e
        return ents[0]

    def _duration(self, clip_id, n_frames, clip):
        d = self.durations.get(clip_id) if self.durations is not None else None
        if d:
            return float(d)
        if n_frames:
            return n_frames * 0.02
        if clip is not None:
            return float(self.index.lens[clip]) / FPS
        return 3.0

    def _ac_same_line(self, st_s, en_s, clip_id):
        """An acoustic/text caption already on this line?  Same caption (clip or Korean text) starting inside the
        line (or up to wm_pre_s before it), or any caption starting within wm_same_s of the line start.  Captions
        of other lines that merely overlap (booth line + PA line) do not block the marker caption."""
        if self.matcher is None:                 # A9 marker-only: there are no acoustic captions
            return None
        ko = self.ko.get(clip_id)
        for ev in self.matcher.events[-30:]:
            if ev.get('src') == 'wm' or ev.get('provisional'):
                continue
            same = ev['clip_id'] == clip_id or (ko is not None and self.ko.get(ev['clip_id']) == ko)
            if same and st_s - self.wp.wm_pre_s <= ev['start_s'] < en_s - 0.3:
                return ev
            if abs(ev['start_s'] - st_s) <= self.wp.wm_same_s:
                return ev
        return None

    # ------------------------------------------------------------ A9: context rule for 1-corrected reads
    @staticmethod
    def _group(clip_id):
        return clip_id.split('/', 1)[0].lower()

    def _level_db(self, a, b):
        """Mean audio power over stream seconds [a, b) in dBFS (None if those blocks are no longer / not yet kept)."""
        num = den = 0.0
        for t0, t1, pw in reversed(self._lvl):
            if t1 <= a:
                break
            ov = min(t1, b) - max(t0, a)
            if ov > 0:
                num += pw * ov
                den += ov
        if den <= 0:
            return None
        return 10.0 * np.log10(num / den + 1e-12)

    def _note_clean(self, clip_id, start_s):
        g = self._group(clip_id)
        if start_s >= self._bank_t.get(g, -1e9):
            self._bank_t[g] = start_s
        if g in self.wp.crew_groups and (self._crew is None or start_s >= self._crew[1]):
            self._crew = (g, start_s)

    def _wm1_context(self, clip_id, start_s):
        """-> (ok, reason).  Marker-only confirmation of a 1-corrected read (see the module doc, A9)."""
        wp = self.wp
        lvl = self._level_db(start_s, start_s + wp.wm1_level_s)
        if lvl is not None and lvl < wp.wm1_min_db:
            return False, f'audio level {lvl:.1f} dBFS < {wp.wm1_min_db:.0f}'
        g = self._group(clip_id)
        lv = f', level {lvl:.1f} dBFS' if lvl is not None else ''
        if g in wp.crew_groups:
            if self._crew is None:
                return False, 'no clean commentary caption yet'
            cg, ct = self._crew
            if start_s - ct > wp.wm1_recent_s:
                return False, f'newest clean commentary caption {start_s - ct:.0f} s ago ({cg})'
            if cg != g:
                return False, f'crew {g} but the game has crew {cg} (clean {start_s - ct:.1f} s ago)'
            return True, f'crew {g}, clean {start_s - ct:.1f} s ago{lv}'
        t = self._bank_t.get(g)
        if t is None or start_s - t > wp.wm1_recent_s:
            return False, f'no clean {g} caption in the last {wp.wm1_recent_s:.0f} s'
        return True, f'bank {g}, clean {start_s - t:.1f} s ago{lv}'

    def _check_pending_marker_locked(self):
        """A9 marker-only: held reads that passed the context rule are captioned at their commit time; reads that
        failed are dropped when no clean decode of the same marker came within wm1_wait_s (stream time)."""
        now = self.hi_s
        for p in list(self.pending):
            if p.get('ok'):
                if now >= p['commit_at']:
                    self.pending.remove(p)
                    self.wm_stats['rule1_pass'] += 1
                    log.info('wm %s id=%d at %.2f: 1 corrected, confirmed by context (%s)', p['clip_id'], p['wm_id'],
                             p['marker_s'], p['reason'])
                    self._commit(p, now, 'context')
            elif now > p['deadline']:
                self.pending.remove(p)
                self.wm_done.append((p['wm_id'], p['marker_s']))
                self.wm_stats['dropped1'] += 1
                self.wm_stats['rule1_fail'] += 1
                log.info('wm %s id=%d at %.2f: 1 corrected, no clean read and %s -> ignored', p['clip_id'],
                         p['wm_id'], p['marker_s'], p['reason'])

    # ------------------------------------------------------------ 2026-12-23: reads next to an exact read
    def _near_drop(self, q, why):
        self.wm_stats['near_exact'] += 1
        log.info('wm %s id=%d at %.2f (1 corrected, hits %d, conf %.1fdB) dropped: exact decode of another id within '
                 '%.1f s%s', q['clip_id'], q['wm_id'], q['marker_s'], q['hits'], q['conf_db'], self.wp.near_exact_s, why)

    def _near_hold(self, p):
        """Keep a read that the near-exact rule stops, until its hold time: more hits of it may follow."""
        p['commit_at'] = p['marker_s'] + self.wp.wm1_hold_s
        self.near.append(p)

    def _check_near_locked(self):
        wp, now = self.wp, self.hi_s
        for q in [q for q in self.near if now >= q['commit_at']]:
            self.near.remove(q)
            g = self._group(q['clip_id'])
            gap = min([abs(s - q['marker_s']) for w, s in self.exact if w != q['wm_id']], default=9.9)
            if not wp.near1 or (g not in wp.crew_groups and g != 'pa'):
                self._near_drop(q, '')
            elif q['hits'] < wp.near1_hits or q['conf_db'] < wp.near1_conf or gap <= wp.near1_gap_s:
                self._near_drop(q, f' (nearest {gap:.2f} s)')
            else:
                ok, why = self._wm1_context(q['clip_id'], q['marker_s'])
                if not ok:
                    self._near_drop(q, f' and {why}')
                    continue
                self.wm_stats['near1_pass'] += 1
                log.info('wm %s id=%d at %.2f: 1 corrected next to an exact read (%.2f s), confirmed by %d hits, '
                         'conf %.1fdB and context (%s)', q['clip_id'], q['wm_id'], q['marker_s'], gap, q['hits'],
                         q['conf_db'], why)
                self._commit(q, now, 'near-repeat')

    # ------------------------------------------------------------ detections
    def _on_detection(self, d):
        with self._lk:
            self._on_detection_locked(d)

    def _near_exact(self, wm_id, t):
        return any(w != wm_id and abs(s - t) <= self.wp.near_exact_s for w, s in self.exact)

    def _make_read(self, d, ent):
        clip_id, fv_ms, nfr = ent
        clip = self.index.id_of.get(clip_id) if hasattr(self.index, 'id_of') else None
        st = d.start_s - max(0.0, fv_ms) / 1000.0
        dur = self._duration(clip_id, nfr, clip)
        return {'wm_id': d.wm_id, 'clip_id': clip_id, 'clip': clip, 'marker_s': d.start_s, 'start_s': st,
                'end_s': st + dur, 'dur': dur, 'n_corr': d.n_corrected, 'conf_db': d.conf_db, 'det_at': d.at_s,
                'hits': d.hits}

    def _on_detection_locked(self, d):
        if d.repeat:                             # one more hit of a 1-corrected read: only its evidence grows
            for p in self.near + self.pending:
                if p['wm_id'] == d.wm_id and abs(p['marker_s'] - d.start_s) < 1.5:
                    p['hits'], p['conf_db'] = max(p.get('hits', 1), d.hits), max(p['conf_db'], d.conf_db)
            return
        self.wm_stats['decodes'] += 1
        if d.n_corrected == 0:
            self.exact.append((d.wm_id, d.start_s))
            for p in [q for q in self.pending if q['wm_id'] != d.wm_id
                      and abs(q['marker_s'] - d.start_s) <= self.wp.near_exact_s]:
                self.pending.remove(p)            # a 1-corrected read next to a real marker: probably a wrong ID
                if self.matcher is None:          # (decided at its hold time, see _check_near_locked)
                    self._near_hold(p)
                    continue
                self.wm_done.append((p['wm_id'], p['marker_s']))
                self.wm_stats['near_exact'] += 1
                log.info('wm %s id=%d at %.2f (1 corrected, pending) dropped: exact decode id=%d at %.2f',
                         p['clip_id'], p['wm_id'], p['marker_s'], d.wm_id, d.start_s)
        elif self._near_exact(d.wm_id, d.start_s) and self.matcher is None:
            ent = self._lookup(d.wm_id)
            if ent is None or any(w == d.wm_id and abs(s - d.start_s) < 1.5 for w, s in
                                  self.wm_done + [(q['wm_id'], q['marker_s']) for q in self.near]):
                self.wm_stats['near_exact'] += 1
                log.info('wm id=%d at %.2f (1 corrected) dropped: exact decode of another id within %.1f s', d.wm_id,
                         d.start_s, self.wp.near_exact_s)
                return
            self._near_hold(self._make_read(d, ent))
            return
        elif self._near_exact(d.wm_id, d.start_s):
            self.wm_stats['near_exact'] += 1
            log.info('wm id=%d at %.2f (1 corrected) dropped: exact decode of another id within %.1f s', d.wm_id,
                     d.start_s, self.wp.near_exact_s)
            return
        ent = self._lookup(d.wm_id)
        if self.on_wm:
            self.on_wm(d, ent)
        if ent is None:
            self.wm_stats['unknown'] += 1
            log.info('wm decode id=%d at %.2f ncorr=%d conf=%.1fdB: not in table', d.wm_id, d.start_s,
                     d.n_corrected, d.conf_db)
            return
        self.near = [q for q in self.near if q['wm_id'] != d.wm_id or abs(q['marker_s'] - d.start_s) >= 1.5]
        if any(w == d.wm_id and abs(s - d.start_s) < 1.5 for w, s in self.wm_done):
            if not d.upgrade:
                self.wm_stats['dup'] += 1
            return
        for p in self.pending:
            if p['wm_id'] == d.wm_id and abs(p['marker_s'] - d.start_s) < 1.5:
                if d.n_corrected == 0:           # clean decode of a pending marker
                    self.pending.remove(p)
                    self._commit(p, max(d.at_s, self._blk_end), 'clean-after-1')
                return
        if d.n_corrected and any(w != d.wm_id and abs(s - d.start_s) < 0.125 for w, s in
                                 self.wm_done[-8:] + [(q['wm_id'], q['marker_s']) for q in self.pending]):
            self.wm_stats['shifted'] = self.wm_stats.get('shifted', 0) + 1     # misaligned read of another marker
            log.info('wm id=%d at %.2f (1 corrected) overlaps another marker -> ignored', d.wm_id, d.start_s)
            return
        p = self._make_read(d, ent)
        clip_id, clip, st, dur = p['clip_id'], p['clip'], p['start_s'], p['dur']
        ac = self._ac_same_line(st, st + dur, clip_id)
        if ac is not None:
            self.wm_stats['suppressed'] += 1
            self.wm_done.append((d.wm_id, d.start_s))
            log.info('wm %s id=%d at %.2f skipped: acoustic caption %s already at %.2f', clip_id, d.wm_id,
                     d.start_s, ac['clip_id'], ac['start_s'])
            return
        if d.n_corrected == 0:
            self._commit(p, max(d.at_s, self._blk_end), 'clean')
            return
        if self.matcher is None:                 # A9 marker-only: context rule instead of acoustic agreement
            ok, why = self._wm1_context(clip_id, d.start_s)
            p.update(ok=ok, reason=why, commit_at=d.start_s + self.wp.wm1_hold_s,
                     deadline=d.start_s + self.wp.wm1_wait_s)
            self.wm_stats['pending1'] += 1
            self.pending.append(p)
            log.info('wm %s id=%d at %.2f: 1 corrected, %s (%s)', clip_id, d.wm_id, d.start_s,
                     'context ok, held %.1f s' % self.wp.wm1_hold_s if ok else 'waiting for a clean read', why)
            return
        if clip is None:
            self.wm_stats['dropped1'] += 1
            self.wm_done.append((d.wm_id, d.start_s))
            log.info('wm %s id=%d at %.2f: 1 corrected, clip not in the acoustic index -> ignored', clip_id,
                     d.wm_id, d.start_s)
            return
        self.wm_stats['pending1'] += 1
        p['deadline'] = d.start_s + self.wp.wm1_wait_s
        p['wall_deadline'] = time.monotonic() + self.wp.wm1_wall_s     # CAP3: never wait on a lagging matcher
        p['key'] = self._caption_key(clip)
        self.pending.append(p)
        self._deferred.append(('propose', clip, int(round(st * FPS))))   # the matcher tracks it (engine thread)
        log.info('wm %s id=%d at %.2f: 1 corrected, waiting for acoustic agreement', clip_id, d.wm_id, d.start_s)

    def _check_pending(self):
        if not self.pending:
            return
        with self._lk:
            if self.matcher is None:
                self._check_pending_marker_locked()
            else:
                self._check_pending_locked()

    def _expire_wall_locked(self):
        """CAP3: drop 1-corrected reads that got no acoustic agreement within wm1_wall_s of real time (any thread;
        touches only the marker bookkeeping).  No agreement = no caption, as before - only the wait is bounded."""
        if not self._live:                       # offline feed(): stream time only, as before
            return
        now = time.monotonic()
        for p in [q for q in self.pending if now > q.get('wall_deadline', float('inf'))]:
            self.pending.remove(p)
            self.wm_done.append((p['wm_id'], p['marker_s']))
            self.wm_stats['dropped1'] += 1
            self.wm_stats['wall_expired1'] += 1
            log.info('wm %s id=%d at %.2f: 1 corrected, no acoustic agreement within %.1f s (acoustic lag %.2f s) '
                     '-> ignored', p['clip_id'], p['wm_id'], p['marker_s'], self.wp.wm1_wall_s, self.ac_lag_s)

    def _check_pending_locked(self):
        m = self.matcher
        now = self._now_s()
        self._expire_wall_locked()
        al = np.flatnonzero(m.alive & (m.upto > 0))
        for p in list(self.pending):
            st = int(round(p['start_s'] * FPS))
            if self._ac_same_line(p['start_s'], p['end_s'], p['clip_id']) is not None:   # the matcher captioned it
                self.pending.remove(p)
                self.wm_done.append((p['wm_id'], p['marker_s']))
                self.wm_stats['suppressed'] += 1
                continue
            mine, rival = None, -1.0
            for s in al.tolist():
                a = m._aligned(s)
                if m.key[s] == p['key'] and abs(a - st) <= self.wp.wm1_align_s * FPS:
                    if (m.upto[s] >= min(self.wp.wm1_heard, int(m.n[s]))   # short clips: all of it heard
                            and (mine is None or m.score[s] > m.score[mine])):
                        mine = s
                elif abs(a - st) <= 30 and m.upto[s] >= self.wp.wm1_heard:
                    rival = max(rival, float(m.score[s]))
            if mine is not None and m.score[mine] >= self.wp.wm1_score and rival <= m.score[mine] + self.wp.wm1_rival:
                self.pending.remove(p)
                p['agree'] = float(m.score[mine])
                self._commit(p, now, 'acoustic-agree')
            elif now > p['deadline']:
                self.pending.remove(p)
                self.wm_done.append((p['wm_id'], p['marker_s']))
                self.wm_stats['dropped1'] += 1
                log.info('wm %s id=%d at %.2f: 1 corrected, no acoustic agreement (best %.3f rival %.3f) -> ignored',
                         p['clip_id'], p['wm_id'], p['marker_s'], float(m.score[mine]) if mine is not None else -1,
                         rival)

    def _commit(self, p, commit_s, why):
        """Caption out now (any thread); matcher-side bookkeeping deferred to the engine thread."""
        m = self.matcher
        self.wm_done.append((p['wm_id'], p['marker_s']))
        self.wm_done = self.wm_done[-64:]
        self.wm_stats['committed1' if p['n_corr'] else 'committed0'] += 1
        if why.startswith('clean'):              # A9: clean reads are the context evidence
            self._note_clean(p['clip_id'], p['start_s'])
        clip = p['clip']
        if m is not None:
            chain = p['start_s'] - m.last_event_end <= m.p.chain_gap
            bt = self._hi_block_t if why.startswith('clean') else self._block_t
        else:                                    # A9 marker-only: everything happens on the marker thread
            chain = p['start_s'] - self._last_end <= getattr(self.params, 'chain_gap', 1.0)
            self._last_end = max(self._last_end, p['end_s'])
            bt = self._hi_block_t
        lag = time.monotonic() - bt if bt is not None else 0.0
        ev = {'clip': clip if clip is not None else -1, 'clip_id': p['clip_id'], 'start_s': p['start_s'],
              'commit_s': commit_s, 'end_s': p['end_s'], 'duration_s': p['dur'], 'score': p['conf_db'],
              'margin': 1.0, 'chain': chain, 'src': 'wm', 'wm_id': p['wm_id'], 'n_corr': p['n_corr'],
              'marker_s': p['marker_s'], 'wm_why': why, 'wm_delay_s': commit_s - p['marker_s'], 'wall_lag_s': lag}
        if m is not None:
            self._deferred.append(('span', p, ev))
        self._event(ev)

    def _apply_deferred(self):
        """Engine thread: matcher-side effects of marker decisions."""
        m = self.matcher
        while self._deferred:
            item = self._deferred.popleft()
            if item[0] == 'propose':
                m._propose(item[1], item[2], 1.0)
                continue
            _, p, ev = item
            a, b = int(round(p['start_s'] * FPS)), int(round(p['end_s'] * FPS))
            m.spans.append((a, b))
            m.spans = m.spans[-50:]
            m.prov.append((a, b))
            m.prov = m.prov[-20:]
            clip = p['clip']
            if clip is not None:                # its own candidate counts as committed (partial echoes must lose)
                for s in np.flatnonzero(m.alive & (m.clip == clip)).tolist():
                    if abs(m._aligned(s) - a) <= 15:
                        m.comm[s] = True
                m.chain_end, m.chain_part = b, int(m.ix.part[clip])
            m.last_event_end = max(m.last_event_end, p['end_s'])
            m.events.append(ev)

    # ------------------------------------------------------------ engine overrides
    def _event(self, ev):
        if ev.get('src') != 'wm':
            return super()._event(ev)
        cid, clip = ev['clip_id'], ev['clip']
        ev['ko'] = self.ko.get(cid)
        ev['en'] = self.index.stt[clip] if self.index is not None and 0 <= clip < len(self.index.stt) else ''
        ev['delay_s'] = ev['commit_s'] - ev['start_s']
        if self.text is not None and clip >= 0:
            self.text.add_active(clip, ev['start_s'], ev['commit_s'])
        log.info('caption %s wm=%d ncorr=%d conf=%.1fdB marker=%.2f start=%.2f commit=%.2f (+%.3fs, wall %.3fs) '
                 'why=%s src=wm ko=%s', cid, ev['wm_id'], ev['n_corr'], ev['score'], ev['marker_s'], ev['start_s'],
                 ev['commit_s'], ev['wm_delay_s'], ev['wall_lag_s'], ev['wm_why'], ev['ko'] or '-')
        if self.on_caption and not self.paused:
            try:                                 # A9: a display-side error must never switch the marker path off
                self.on_caption(ev)
            except Exception:  # noqa: BLE001
                log.exception('caption callback failed for %s (marker path stays on)', cid)

    def _on_break(self, why, t=None):
        """The audio was interrupted (device change / loss, detector error): start afresh, see the module doc."""
        with self._lk:
            for p in self.pending + self.near:
                log.info('wm %s id=%d at %.2f: 1 corrected, dropped (break: %s)', p['clip_id'], p['wm_id'],
                         p['marker_s'], why)
            self.pending, self.near = [], []
            self.exact.clear()
            self._lvl.clear()
            self.det, self.dets, self.det_rate = None, [], None
            if self._gap_from is None and self.hi_s > 0:
                self._gap_from = (self._hi_block_t,)
            self.breaks += 1
        log.info('marker detector restarted: %s', why)

    def push_hi(self, rate, x, t=None):
        if not rate:                             # break from the capture: x = reason
            self._on_break(str(x), t)
            return
        if not self.wp.enabled or x is None or not len(x):
            return
        if self._gap_from is not None and self.matcher is not None:
            self._gap_from = None                # (acoustic path: both clocks just leave the gap out)
        if self._gap_from is not None:           # first audio after a break: move the stream clock on by the gap
            t_old = self._gap_from[0]
            self._gap_from = None
            self.hi_s += max(2.0, t - t_old) if t is not None and t_old is not None else 2.0
        self._hi_block_t = t
        n_sig = x.shape[1] if x.ndim > 1 else 1
        if self.det is None or rate != self.det_rate or n_sig != len(self.dets):
            if rate == self.det_rate and self.wm_state == 'rate':
                return                           # known to be too low; a device with another rate brings a new try
            if self.det is not None:
                self._on_break('audio format changed', t)
                self._gap_from = None
                self.hi_s += 2.0
            self.det_rate = rate
            try:
                self.dets = [WmDetector(rate, dom=self.wp.dom) for _ in range(n_sig)]
            except ValueError as exc:
                log.warning('wm detector off for this device: %s', exc)
                self.wm_state = 'rate'
                return
            self.det, self.det_t0 = self.dets[0], self.hi_s
            if self.wm_state == 'rate':
                self.wm_state = 'ok'
            log.info('wm detector on %d Hz audio%s', rate, f' ({n_sig} signals)' if n_sig > 1 else '')
        t0 = time.thread_time()
        self._blk_end = self.hi_s + len(x) / rate      # a caption is out when this block is processed
        if self.matcher is None:                 # A9: block power for the level check of 1-corrected reads
            x32 = np.asarray(x, np.float32)
            pw = float(np.dot(x32, x32)) / len(x32) if n_sig == 1 else float((x32 * x32).mean(axis=0).max())
            self._lvl.append((self.hi_s, self._blk_end, pw))
        if n_sig == 1:
            found = self.det.push(x)
        else:                                    # both signals of a 5.1 / 7.1 device; exact reads first
            found = sorted((d for c, det in enumerate(self.dets) for d in det.push(x[:, c])),
                           key=lambda d: d.n_corrected)
        for d in found:
            if self.det_t0:
                d.start_s += self.det_t0
                d.at_s += self.det_t0
            self._on_detection(d)
        if self.matcher is None:
            self.hi_s += len(x) / rate
            if self.pending or self.near:
                with self._lk:
                    self._check_pending_marker_locked()
                    self._check_near_locked()
            self.wm_cpu += time.thread_time() - t0
            return
        if self.pending and self._live:
            with self._lk:
                self._expire_wall_locked()
        self.wm_cpu += time.thread_time() - t0
        self.hi_s += len(x) / rate

    def push16(self, x, flush=False):
        self._p16.append(x)
        self._p16n += len(x)
        if self._p16n >= self.wp.matcher_block_s * 16000 or flush:
            y = np.concatenate(self._p16)
            self._p16, self._p16n = [], 0
            self._apply_deferred()
            self.push(y)
            t0 = time.thread_time()
            self._apply_deferred()
            self._check_pending()
            self.wm_cpu += time.thread_time() - t0

    def _to16(self, x16, hi):
        """16 kHz block of a queue item (resampled here when capture sent only the hi-rate block)."""
        if x16 is not None:
            return x16
        if hi is None:
            return np.empty(0, np.float32)
        rate, x = hi
        if x.ndim > 1:
            x = x.mean(axis=1, dtype=np.float32)
        if self._rs16 is None or self._rs16.rate != int(rate):
            from .features import StreamResampler
            self._rs16 = StreamResampler(rate)
        return self._rs16.push(x)

    def skip_audio(self, seconds, why):
        """CAP3: the acoustic path drops `seconds` of audio (backlog or lost blocks) and keeps its clock aligned with
        the marker path.  Pending 16 kHz samples are matched first; the resampler restarts after the gap."""
        n = int(round(seconds * 16000))
        if n <= 0:
            return
        if self._p16:
            self.push16(np.empty(0, np.float32), flush=True)
        self._apply_deferred()
        self.matcher.skip(n)
        self.audio_s += n / 16000
        self._rs16 = None
        self.skipped_s += n / 16000
        self.skips += 1
        log.info('acoustic path: skipped %.2f s of audio (%s); total %.1f s in %d skips', n / 16000, why,
                 self.skipped_s, self.skips)
        self._check_pending()

    def feed(self, item, flush=False):
        """One queue item (t, x16, hi) — also usable directly by offline tests (x16 may be None)."""
        t, x16 = item[0], item[1]
        hi = item[2] if len(item) > 2 else None
        self._block_t = t
        if hi is not None:
            self.push_hi(hi[0], hi[1], t)
        if self.matcher is None:                 # A9 marker-only
            return
        self.push16(self._to16(x16, hi), flush)

    def _wm_loop(self):
        from .capture import set_thread_priority, THREAD_PRIORITY_ABOVE_NORMAL
        set_thread_priority(THREAD_PRIORITY_ABOVE_NORMAL)
        while not self.stop_event.is_set():
            try:
                t, rate, x = self.wm_q.get(timeout=0.2)
            except queue.Empty:
                continue
            try:
                if self._break_due is not None:
                    why, self._break_due = self._break_due, None
                    self._on_break(why, t)
                self.push_hi(rate, x, t)
                if self._fails:
                    self._marker_ok()
            except Exception:  # noqa: BLE001  (never take the captions down with it)
                self._marker_failed()

    def _marker_ok(self):
        """Marker thread, after an error: back to normal once 5 s of audio went through again."""
        now = time.monotonic()
        if self._ok_since is None:
            self._ok_since = now
        elif self.wm_state == 'error' and now - self._ok_since >= 5.0:
            self.wm_state = 'ok'
            log.info('marker path works again')
        if now - self._fails[-1] > self.wp.fail_window_s:
            self._fails.clear()

    def _marker_failed(self):
        """Marker thread: an exception while decoding.  New detector and go on; repeated errors wait longer."""
        now = time.monotonic()
        while self._fails and now - self._fails[0] > self.wp.fail_window_s:
            self._fails.popleft()
        self._fails.append(now)
        self._ok_since = None
        self.wm_fail_total += 1
        n = len(self._fails)
        wait = 0.0 if n == 1 else min(30.0, 0.5 * 2 ** (n - 2))
        log.error('wm detector failed (%d in %.0f s); new detector%s', n, self.wp.fail_window_s,
                  f' after {wait:.1f} s' if wait else '', exc_info=n <= 3)
        if n >= 3:
            self.wm_state = 'error'
        try:
            self._on_break('error in the marker path')
        except Exception:  # noqa: BLE001
            log.exception('marker path reset failed')
        if wait:
            self.stop_event.wait(wait)
            try:                                 # what piled up meanwhile is too old to caption
                while True:
                    self.wm_q.get_nowait()
            except queue.Empty:
                pass

    def _process(self, items):
        """Engine thread (CAP3): drop the backlog if the acoustic path is more than skip_lag_s behind, then match the
        rest in chunks of up to max_batch_s (one larger matcher step costs much less than many 30 ms steps)."""
        wp = self.wp
        now = time.monotonic()
        lag = now - items[0][0]
        if lag > wp.skip_lag_s:
            k = 0
            while k < len(items) - 1 and items[k][0] < now - wp.skip_keep_s:
                k += 1
            drop = sum(_dur(it[1], it[2]) + (it[3] if len(it) > 3 else 0.0) for it in items[:k])
            items = items[k:]
            self.skip_audio(drop, f'acoustic path {lag:.1f} s behind')
        total = sum(_dur(it[1], it[2]) for it in items)
        batch = min(wp.max_batch_s, max(wp.matcher_block_s, total))
        for it in items:
            lost = it[3] if len(it) > 3 else 0.0
            if lost > 0:
                self.skip_audio(lost, 'engine queue full')
            self._block_t = it[0]
            x = self._to16(it[1], it[2])
            self._p16.append(x)
            self._p16n += len(x)
            if self._p16n >= batch * 16000:
                self.push16(np.empty(0, np.float32), flush=True)
        if self._p16n >= wp.matcher_block_s * 16000:
            self.push16(np.empty(0, np.float32), flush=True)
        self.ac_lag_s = time.monotonic() - items[-1][0]
        self.ac_lag_max_s = max(self.ac_lag_max_s, self.ac_lag_s)

    def state(self):
        """-> (code, Korean text) of what is really going on (status line, tray)."""
        cap, now = self.capture, time.monotonic()
        cs = getattr(cap, 'state', None)
        if cs == 'no_device':
            return 'no_device', '소리 장치 없음, 기다리는 중'
        if cs in ('starting', 'reopening'):
            return 'reopening', '소리 장치 여는 중'
        if cs == 'stopped' and not self.stop_event.is_set():
            return 'no_device', '소리 읽기 멈춤'
        if cs == 'listening' and now - getattr(cap, 'beat', now) > 5:
            return 'no_device', '소리 읽기 응답 없음'
        if self.wm_state == 'error':
            return 'error', '표식 처리 오류, 다시 시도 중'
        if self.wm_state == 'rate':
            return 'rate', f'이 소리 장치({self.det_rate} Hz)는 표식을 못 읽음'
        if cs == 'listening' and (self._hi_block_t is None or now - self._hi_block_t > 5):
            return 'silent', '듣는 중, 나오는 소리 없음'
        return 'ok', '듣는 중'

    def _run_marker_only(self):
        while not self.stop_event.is_set():      # a failed table reload etc. must not end the housekeeping
            try:
                return self._marker_only_loop()
            except Exception:  # noqa: BLE001
                log.exception('housekeeping failed; going on')
                self.stop_event.wait(5)

    def _start_wm_thread(self):
        self._wm_thread = threading.Thread(target=self._wm_loop, daemon=True, name='wm-detector')
        self._wm_thread.start()

    def _marker_only_loop(self):
        """A9: engine thread without the acoustic path - table reloads and the 10 s status line only (the marker
        thread does all the caption work)."""
        last_report = time.monotonic()
        rep_p = time.process_time()
        while not self.stop_event.wait(0.5):
            now = time.monotonic()
            if self._wm_thread is not None and not self._wm_thread.is_alive():
                log.error('marker thread ended; starting a new one')
                self._start_wm_thread()
            if now - self._ko_check > 5:
                self._ko_check = now
                if self.ko.reload():
                    log.info('Korean table reloaded: %d rows', len(self.ko))
                if self.wmt is not None and self.wmt.reload():
                    log.info('wm table reloaded: %d ids', len(self.wmt))
            if self.on_status and now - last_report > 10:
                cp = time.process_time()
                pcpu = (cp - rep_p) / (now - last_report)
                rep_p, last_report = cp, now
                wcpu = self.wm_cpu / max(1e-6, self.hi_s)
                st = self.wm_stats
                n = self.status_numbers()
                crew = f'{self._crew[0]} {self.hi_s - self._crew[1]:.0f}초 전' if self._crew else '-'
                self.on_status(
                    f'{self.state()[1]} (표식만, 소리 비교 꺼짐) · 지난 10초 CPU 프로세스 {pcpu * 100:.0f}% (한 코어 기준)'
                    f' · 표식 CPU {wcpu * 100:.1f}% · 표식 자막 {st["committed0"] + st["committed1"]}'
                    f' (해독 {st["decodes"]}, 표에 없음 {st["unknown"]}, 1비트 보정 문맥 통과 {st["rule1_pass"]}'
                    f' / 버림 {st["rule1_fail"]}, 다른 표식 옆 통과 {st["near1_pass"]} / 버림 {st["near_exact"]})'
                    f' · 최근 해설진 {crew}'
                    f' · 캡처 손실 {n["cap_lost_s"]:.2f}s (넘침 {n["cap_overflows"]}회, 표식 큐 버림 {n["wm_drops"]},'
                    f' 최대 공백 {n["cap_max_gap_s"]:.3f}s)'
                    + (f' · 장치 다시 엶 {n["cap_reopens"] - 1}회' if n["cap_reopens"] > 1 else '')
                    + (f' · 표식 오류 {self.wm_fail_total}회' if self.wm_fail_total else ''))

    def status_numbers(self):
        cap = self.capture
        return {'ac_lag_s': self.ac_lag_s, 'ac_lag_max_s': self.ac_lag_max_s, 'skipped_s': self.skipped_s,
                'skips': self.skips, 'queue_drops': getattr(cap, 'overruns', 0),
                'cap_overflows': getattr(cap, 'overflows', 0), 'cap_lost_s': getattr(cap, 'lost_s', 0.0),
                'cap_max_gap_s': getattr(cap, 'max_gap_s', 0.0), 'wm_drops': self.queue.wm_drops,
                'feeder_late_s': getattr(cap, 'late_s', None), 'cap_reopens': getattr(cap, 'reopens', 0),
                'breaks': self.breaks, 'wm_fails': self.wm_fail_total}

    def run(self):
        self._live = True
        last_report = time.monotonic()
        rep_p, rep_e = time.process_time(), time.thread_time()
        if self.asr is not None and hasattr(self.asr, 'start'):
            self.asr.start()
        if self.wp.enabled and self._wm_thread is None:
            self._start_wm_thread()
        if self.matcher is None:
            return self._run_marker_only()
        while not self.stop_event.is_set():
            try:
                item = self.queue.get(timeout=0.2)
            except queue.Empty:
                continue
            items = [item]
            while True:
                try:
                    items.append(self.queue.get_nowait())
                except queue.Empty:
                    break
            self._process(items)
            now = time.monotonic()
            if now - self._ko_check > 5:
                self._ko_check = now
                if self.ko.reload():
                    log.info('Korean table reloaded: %d rows', len(self.ko))
                if self.wmt is not None and self.wmt.reload():
                    log.info('wm table reloaded: %d ids', len(self.wmt))
            if self.on_status and now - last_report > 10:
                cp, ce = time.process_time(), time.thread_time()
                pcpu, ecpu = (cp - rep_p) / (now - last_report), (ce - rep_e) / (now - last_report)
                rep_p, rep_e, last_report = cp, ce, now
                wcpu = self.wm_cpu / max(1e-6, self.hi_s)
                st = self.wm_stats
                n = self.status_numbers()
                msg = (f'듣는 중 · 후보 {int(self.matcher.alive.sum())} · 지난 10초 CPU 프로세스 {pcpu * 100:.0f}%'
                       f' 음향 {ecpu * 100:.0f}% (한 코어 기준) · 표식 CPU {wcpu * 100:.1f}%'
                       f' · 표식 자막 {st["committed0"] + st["committed1"]}'
                       f' (해독 {st["decodes"]}, 표에 없음 {st["unknown"]}, 보류 버림 {st["dropped1"]}'
                       f', 3초 초과 버림 {st["wall_expired1"]})'
                       f' · 음향 밀림 {n["ac_lag_s"]:.2f}s (최대 {n["ac_lag_max_s"]:.2f}s, 건너뜀 {n["skipped_s"]:.1f}s/'
                       f'{n["skips"]}회) · 캡처 손실 {n["cap_lost_s"]:.2f}s (넘침 {n["cap_overflows"]}회,'
                       f' 큐 버림 {n["queue_drops"]}, 표식 큐 버림 {n["wm_drops"]}, 최대 공백 {n["cap_max_gap_s"]:.3f}s)')
                self.on_status(msg)
