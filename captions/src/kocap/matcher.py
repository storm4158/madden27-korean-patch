"""Streaming matcher: 16 kHz audio blocks in, caption events out.

Per block (normally 100 ms):
  1. features   denoised contract vectors (for retrieval) + a speech mask: time-frequency cells clearly above the
                background noise floor (for matching)
  2. retrieval  every `qstep` frames the last 0.4 s is embedded and looked up in the IVF index; each hit proposes a
                candidate (clip, start frame) = query position - anchor position
  3. tracking   per candidate and alignment offset (-2..+2 frames): masked cosine between the clean clip frame and
                the stream frame over the stream's reliable bands; frames weighted by how much of them is speech.
                All candidates are updated together (slot arrays, one vectorised pass per block).
  4. commit     a candidate is shown when
                  - enough of it is heard: past its unique point (+guard) or its end; clips that are the opening of a
                    longer clip also need `post` frames after their end
                  - weighted mean similarity >= t_abs over the heard part and >= t_dist over the distinguishing part
                  - against every overlapping competitor with a different caption: weighted margin >= `margin` on the
                    frames where the two clips differ; if they do not differ on the common part, the longer one must
                    be confirmed (or refuted) by the audio after the shorter one ends
                Each audio region is captioned once (no retraction, no flicker).
Events: dict(clip, clip_id, start_s, commit_s, end_s, score, margin, chain).
"""
import time
from dataclasses import dataclass

import numpy as np

from .features import HOP, RATE, QSCALE, StreamFeaturizer, masked_cos   # noqa: F401 (HOP: skip())

FPS = RATE // HOP     # 100 frames per second


@dataclass
class Params:
    qstep: int = 2            # query every n frames
    nprobe: int = 16
    topk: int = 24
    hit_min: float = 0.60     # retrieval similarity needed to propose a candidate
    max_cands: int = 256
    delta: int = 2            # +- alignment search (frames)
    min_heard: int = 25       # frames that must be heard before any commit (or the whole clip if shorter)
    min_weight: float = 25.0  # speech-weighted frames needed (0.25 s of real speech; or 60 % of a shorter clip)
    lead: int = 30            # frames of stream after the first speech frame of the candidate before it may commit
                              # (any clip that really starts there must have had time to be retrieved: anchor width, 24 or 40)
    guard: int = 2            # frames past the unique point
    post: int = 25            # frames past the end for clips that open a longer clip
    t_abs: float = 0.74       # real game 2026-12-16 (was 0.86; eval/calibrate.py synthetic noise); strict banks keep t_abs_strict
    t_clean: float = 0.95     # ... required when (almost) all bands are reliable (clean audio): an exact clip
                              # scores ~0.98 there, so 0.85-0.9 means "a similar take / same words, not this clip"
    rel0: float = 0.80        # reliable-band fraction at/below which t_abs applies (linear up to t_clean at 1.0)
    short_n: int = 200        # clips shorter than this (frames) need up to `short_extra` more similarity: short
    short_extra: float = 0.04  # clips (names, numbers) match unrelated speech/chants more easily
    t_dist: float = 0.72      # ... over the distinguishing span
    dist_weight: float = 8.0  # speech-weighted frames needed in the distinguishing span
    margin: float = 0.08      # weighted margin over competitors
    comp_weight: float = 3.0  # difference weight needed to claim a margin
    comp_window: float = 0.25  # competitors scoring more than this below the candidate are ignored
    t_dead: float = 0.35      # drop candidates whose running mean falls below this ...
    dead_after: int = 40      # ... after this many frames
    speech_rms: float = 0.0015  # windows quieter than this are not queried
    gamma: float = 3.0        # speech mask: power > gamma * noise floor
    history: int = 1600       # frames of stream kept (16 s)
    denoise: bool = True
    eq: float = 0.7           # long-term spectral equalisation towards the catalog mean (features.StreamFeaturizer);
                              # 0.7 since 2026-12-16 (real game recording: 2 -> 5 of 32 lines, sim eval wrong 4 -> 3)
    eq_tau: float = 30.0      # ... averaging time, seconds
    chain_gap: float = 0.8    # seconds: a caption starting this soon after the previous one ended continues it
    chain_boost: bool = True  # after a P1/P2 fragment, the next fragment (P2/P3, from wave names) may commit sooner
    chain_lead: int = 26      # ... with this lead
    chain_weight: float = 20.0  # ... and this much speech
    chain_window: int = 150   # ... if it starts within this many frames after the previous fragment's end
    provisional: bool = True  # show the common caption prefix of still-competing clips (needs prefix_fn)
    commit: bool = True       # False = shadow mode (log decisions only, for calibration)
    shadow_floor: float = 0.68
    # text path (engine.py / asr.py / asrmatch.py, 2026-12-16): Whisper recognition aligned with catalog transcripts.
    # Real 33-min game: acoustic alone 69/297 lines, with the text path ~207/297.  False = acoustic only (as before).
    lead_pad: int = 0         # lead is at least the anchor width + this (frames)
    strict_banks: str = 'cadence,pchat'  # on-field shouts: short, unverifiable, easily matched by crowd noise ->
    t_abs_strict: float = 0.90           # they need more than before (real game: crowd noise matched them)
    margin_strict: float = 0.15
    strict_words: int = 1                # clips whose transcript has at most this many words are strict too
    max_delay: float = 0.0               # > 0: never commit later than this many s after the clip start
    bank_prior: bool = False  # session booth prior: after bank_prior_n booth captions, drop the other booth banks
    bank_prior_n: int = 4
    booth_banks: str = 'tv,broadcast'   # mutually exclusive booth crews (one per game)
    bank_prior_drop: str = 'host'       # also dropped once the booth is known (crew-specific extras)
    t_hint: float = 0.62      # fusion: required score for a clip an external text path hinted (StreamMatcher.hint)
    t_hint_dist: float = 0.55 # fusion: recent-window similarity needed for a hinted clip
    margin_hint: float = -1.0 # fusion: margin over non-hinted competitors (-1 = the text path decides between them)
    hint_window: int = 40     # frames: a hint applies to slots whose start is this close to the hinted start
    exclude_banks: str = ''   # static exclusion (tests)
    xfer: float = 0.0         # strength of the game transfer correction (features.GAME_TRANSFER)
    match_denoise: bool = True   # matching on noise-floor-subtracted bands (real game 2026-12-16: +recall)
    key_by_english: bool = False  # clips with the same English transcript never compete (engine caption_key)
    asr: bool = False         # default OFF (2026-12-16: ~3 s latency rejected by the user); --params {"asr": true} to try
    asr_step: float = 1.0     # seconds between recognitions (each covers the last asr_win seconds)
    asr_win: float = 6.0
    asr_compute: str = 'float16'  # 'int8_float16' = lighter (less VRAM); a longer asr_step also lowers GPU use


class StreamMatcher:
    def __init__(self, index, params=None, caption_key=None, on_event=None):
        self.ix = index
        self.p = p = params or Params()
        H = p.history
        self.feat = StreamFeaturizer(denoise=p.denoise, gamma=p.gamma, eq=p.eq, eq_tau=p.eq_tau,
                                     eq_ref=getattr(index, 'cat_mean', None), match_denoise=p.match_denoise,
                                     xfer=p.xfer)
        self.r_feat = np.zeros((H, 32), np.float32)
        self.r_sm = np.zeros((H, 32), np.float32)
        self.r_m = np.zeros((H, 32), np.float32)
        self.r_cnt = np.zeros(H, np.float32)
        self.r_w = np.zeros(H, np.float32)
        self.r_rms = np.zeros(H, np.float32)
        self.newest = -1
        self.next_query = 0
        S, K, L = p.max_cands, 2 * p.delta + 1, int(index.lens.max())
        self.K, self.L = K, L
        self.clip = np.full(S, -1, np.int64)
        self.start = np.zeros(S, np.int64)
        self.n = np.zeros(S, np.int64)
        self.upto = np.zeros(S, np.int64)
        self.alive = np.zeros(S, bool)
        self.comm = np.zeros(S, bool)
        self.key = np.zeros(S, np.int64)
        self.best_hit = np.zeros(S, np.float32)
        self.score = np.zeros(S, np.float32)
        self.wsum = np.zeros(S, np.float32)
        self.dbest = np.zeros(S, np.int64)
        self.sumw = np.zeros((S, K), np.float64)
        self.sumcw = np.zeros((S, K), np.float64)
        self.sumrw = np.zeros((S, K), np.float64)   # sum of weight x reliable-band count
        self.rel = np.zeros(S, np.float32)
        self.fs = np.full(S, -1, np.int64)            # first speech frame (clip frame index), -1 = not yet
        self.cos = np.zeros((S, K, L), np.float32)
        self.w = np.zeros((S, K, L), np.float32)
        self.slot_of = {}
        self.events = []
        self.shadow = []
        self.spans = []
        self.logged = {}
        self.refs = [None] * S
        self.on_event = on_event
        self.caption_key = caption_key or (lambda c: int(self.ix.dup[c]))
        self.cpu = 0.0
        self.last_event_end = -1e9
        self.debug = False
        self.chain_end, self.chain_part = -10**9, 0
        self.prefix_fn = None      # clips -> common caption prefix (str) or None; set by the engine
        self.prov = []             # (start, end) regions that already got a provisional caption
        if not hasattr(index, 'part'):
            import re
            rx = re.compile(r'(?:^|_)p(\d)_')
            index.part = np.array([int(m.group(1)) if (m := rx.search(w.rsplit('/', 1)[-1])) else 0
                                   for w in index.waves], np.int8)
        sb = tuple(b for b in p.strict_banks.split(',') if b)
        self.strict = np.array([b in sb for b in index.banks], bool) if sb else np.zeros(index.n, bool)
        self.bank_arr = np.asarray(index.banks)
        self.ban = np.isin(self.bank_arr, [b for b in p.exclude_banks.split(',') if b]) if p.exclude_banks else None
        self.booth_votes = {}
        self.hints = []           # (clip set, start frame, until frame) from an external text path
        if p.strict_words > 0 and hasattr(index, 'stt'):   # one-word clips (spliced names, numbers, shouts)
            self.strict |= np.array([len(t.split()) <= p.strict_words for t in index.stt], bool)

    # ---------------------------------------------------------------- input
    def push(self, samples16k):
        t0 = time.process_time()
        out = self.feat.push(samples16k)
        if out is not None:
            n = len(out['feats'])
            idx = np.arange(out['first'], out['first'] + n) % self.p.history
            self.r_feat[idx] = out['feats']
            self.r_sm[idx] = out['sm']
            self.r_m[idx] = out['m']
            self.r_cnt[idx] = out['cnt']
            self.r_w[idx] = out['w']
            self.r_rms[idx] = out['rms']
            self.newest = out['first'] + n - 1
            self._retrieve()
            self._track()
            self._decide()
        self.cpu += time.process_time() - t0

    def skip(self, n_samples):
        """CAP3: n_samples of 16 kHz audio were not heard (the engine dropped them to catch up, or capture lost
        them).  Advance the stream clock by exactly that much so frame times stay equal to the ID-marker path's
        stream time; the skipped frames are blank (no retrieval, no matching) and candidates that were being tracked
        across the gap are dropped (committed ones stay: they only block echoes).  Returns the frames skipped."""
        n_samples = int(n_samples)
        if n_samples <= 0:
            return 0
        f, H = self.feat, self.p.history
        total = f.base + len(f.buf) + n_samples          # absolute index of the next sample that will arrive
        new_done = max(f.frames_done, total // HOP)     # first frame computed after the gap
        f.buf = np.zeros(total - new_done * HOP, np.float32)   # < HOP samples of padding keep the alignment exact
        f.base = new_done * HOP
        skipped = new_done - f.frames_done
        f.frames_done = new_done
        a, b = self.newest + 1, new_done                 # ring rows of the blank frames
        if b > a:
            rows = np.arange(max(a, b - H), b) % H
            for r in (self.r_feat, self.r_sm, self.r_m):
                r[rows] = 0.0
            for r in (self.r_cnt, self.r_w, self.r_rms):
                r[rows] = 0.0
            self.newest = b - 1
        self.next_query = max(self.next_query, new_done)
        for s in np.flatnonzero(self.alive & ~self.comm).tolist():
            self._free(int(s))
        return skipped

    def ref(self, clip, a, b):
        o = self.ix.clip_off[clip]
        return np.asarray(self.ix.frames[o + a:o + b], np.float32) / QSCALE

    # ---------------------------------------------------------------- retrieval
    def _retrieve(self):
        w = self.ix.width
        last = self.newest - w + 1
        if last < self.next_query:
            return
        pos = np.arange(self.next_query, last + 1, self.p.qstep)
        self.next_query = int(pos[-1]) + self.p.qstep
        lv = self.r_rms[(pos[:, None] + np.arange(0, w, 4)[None, :]) % self.p.history]
        pos = pos[(lv > self.p.speech_rms).mean(axis=1) >= 0.5]
        if len(pos) == 0:
            return
        lo = int(pos.min())
        x = self.r_feat[np.arange(lo, int(pos.max()) + w) % self.p.history]
        q = self.ix.proj.embed(x, pos - lo)
        res = self.ix.search(q, nprobe=self.p.nprobe, topk=self.p.topk, min_sim=self.p.hit_min)
        for p, (s, clips, apos) in zip(pos.tolist(), res):
            for sim, c, a in zip(s.tolist(), clips.tolist(), apos.tolist()):
                self._propose(c, p - a, sim)

    def _covered(self, start, n):
        for a, b in self.spans:
            ov = min(b, start + n) - max(a, start)
            if ov > 10 and ov > min(0.3 * n, 40):
                return True
        return False

    def _propose(self, clip, start, sim):
        if self.ban is not None and self.ban[clip]:
            return
        for d in (0, -1, 1, -2, 2, -3, 3):
            s = self.slot_of.get((clip, start + d))
            if s is not None:
                self.best_hit[s] = max(self.best_hit[s], sim)
                return
        n = int(self.ix.lens[clip])
        if self._covered(start, n) or start + n < self.newest - self.p.history + 50:
            return
        free = np.flatnonzero(~self.alive)
        if len(free):
            s = int(free[0])
        else:
            rank = np.where(self.upto >= 30, self.score, self.best_hit)
            rank = np.where(self.comm, 9.0, rank)
            s = int(np.argmin(rank))
            if rank[s] >= sim:
                return
            self._free(s)
        self.clip[s], self.start[s], self.n[s] = clip, start, n
        self.upto[s] = 0
        self.alive[s], self.comm[s] = True, False
        self.key[s] = self.caption_key(clip)
        self.best_hit[s] = sim
        self.score[s] = self.wsum[s] = 0.0
        self.dbest[s] = self.p.delta
        self.sumw[s] = self.sumcw[s] = self.sumrw[s] = 0.0
        self.fs[s] = -1
        self.slot_of[(clip, start)] = s
        self.refs[s] = self.ix.ref(clip)
        self.logged.pop(s, None)

    def _vote_bank(self, clip):
        booths = [b for b in self.p.booth_banks.split(',') if b]
        b = self.bank_arr[clip]
        if b not in booths or getattr(self, 'booth', None):
            return
        self.booth_votes[b] = self.booth_votes.get(b, 0) + 1
        tot = sum(self.booth_votes.values())
        if self.booth_votes[b] >= self.p.bank_prior_n and self.booth_votes[b] >= 0.75 * tot:
            self.booth = b
            drop = [x for x in booths if x != b] + [x for x in self.p.bank_prior_drop.split(',') if x]
            ban = np.isin(self.bank_arr, drop)
            self.ban = ban if self.ban is None else (self.ban | ban)
            for o in np.flatnonzero(self.alive & ban[self.clip]):
                if not self.comm[o]:
                    self._free(int(o))

    def _free(self, s):
        self.alive[s] = False
        self.slot_of.pop((int(self.clip[s]), int(self.start[s])), None)

    # ---------------------------------------------------------------- tracking (vectorised over all slots)
    def _track(self):
        p, D, H = self.p, self.p.delta, self.p.history
        al = np.flatnonzero(self.alive)
        if len(al) == 0:
            return
        oldest = self.newest - H + 1 + D
        hi = np.minimum(self.n[al], self.newest - D - self.start[al] + 1)
        lo = np.maximum(np.maximum(self.upto[al], oldest - self.start[al]), 0)
        m = hi > lo
        sl, lo, hi = al[m], lo[m], hi[m]
        if len(sl):
            cnt = hi - lo
            rep = np.repeat(sl, cnt)
            i = np.arange(int(cnt.sum())) - np.repeat(np.cumsum(cnt) - cnt, cnt) + np.repeat(lo, cnt)
            ref = np.concatenate([self.refs[x][a:b] for x, a, b in zip(sl.tolist(), lo.tolist(), hi.tolist())])
            base = self.start[rep] + i - D
            S = len(self.alive)
            for k in range(self.K):
                rows = (base + k) % H
                c = masked_cos(ref, self.r_sm[rows], self.r_m[rows], self.r_cnt[rows]).astype(np.float32)
                w = self.r_w[rows]
                self.cos[rep, k, i] = c
                self.w[rep, k, i] = w
                self.sumw[:, k] += np.bincount(rep, w, minlength=S)
                self.sumcw[:, k] += np.bincount(rep, c * w, minlength=S)
                self.sumrw[:, k] += np.bincount(rep, self.r_cnt[rows] * w, minlength=S)
            self.upto[sl] = hi
        sc = self.sumcw[al] / np.maximum(self.sumw[al], 1e-6)
        db = np.argmax(sc, axis=1)
        self.dbest[al] = db
        self.score[al] = sc[np.arange(len(al)), db]
        self.wsum[al] = self.sumw[al, db]
        self.rel[al] = self.sumrw[al, db] / np.maximum(self.sumw[al, db], 1e-6) / 32.0
        for s in al[self.fs[al] < 0]:
            h = int(self.upto[s])
            if h:
                hit = np.flatnonzero(self.w[s, self.dbest[s], :h] > 0.3)
                if len(hit):
                    self.fs[s] = int(hit[0])
        end = self.start[al] + self.n[al]
        dead = ((self.upto[al] >= p.dead_after) & (self.wsum[al] >= 10) & (self.score[al] < p.t_dead)
                & ~self.comm[al])
        dead |= end + 2 * FPS < self.newest
        dead |= self.comm[al] & (end + 50 < self.newest)
        for s in al[dead]:
            self._free(int(s))

    # ---------------------------------------------------------------- decisions
    def _aligned(self, s):
        return int(self.start[s] + self.dbest[s] - self.p.delta)

    def _decide(self):
        p = self.p
        u = self.ix.uniq[np.maximum(self.clip, 0)]
        need = np.maximum(np.minimum(p.min_heard, self.n), np.minimum(self.n, u + p.guard))
        floor = p.shadow_floor if not p.commit else p.t_abs
        elig = np.flatnonzero(self.alive & ~self.comm & (self.upto >= need) & (self.score >= floor))
        for s in elig[np.argsort(-self.score[elig])]:
            if self.comm[s] or not self.alive[s]:
                continue
            st, n, h, k = self._aligned(s), int(self.n[s]), int(self.upto[s]), int(self.dbest[s])
            if self._covered(st, n):
                continue
            us = int(u[s])
            a = max(0, min(us, h - 20) - 10)
            wd = self.w[s, k, a:h]
            dist_w = float(wd.sum())
            dist = float((self.cos[s, k, a:h] * wd).sum() / max(dist_w, 1e-6))
            post_ok = (not self.ix.prefix[self.clip[s]]) or self.newest >= st + n + p.post
            lead, min_w = max(p.lead, self.ix.width + p.lead_pad), p.min_weight
            if (p.chain_boost and self.chain_part and self.ix.part[self.clip[s]] == self.chain_part + 1
                    and self.chain_end - 30 <= st <= self.chain_end + p.chain_window):
                lead, min_w = max(p.chain_lead, self.ix.width + 2), p.chain_weight
            post_ok = post_ok and self.fs[s] >= 0 and self.newest >= st + int(self.fs[s]) + lead
            t_req = self.required(self.rel[s]) + p.short_extra * max(0.0, (p.short_n - n) / p.short_n)
            strict = bool(self.strict[self.clip[s]])
            hint = self._hint_of(s) if self.hints else None
            if strict:
                t_req = max(t_req, p.t_abs_strict)
            elif hint is not None:
                t_req = min(t_req, p.t_hint)
            if p.commit:
                if p.max_delay > 0 and (self.newest - st) / FPS > p.max_delay:
                    continue                          # too late to be useful (the line is mostly over)
                t_d = min(p.t_dist, p.t_hint_dist) if hint is not None and not strict else p.t_dist
                if not (self.score[s] >= t_req and self.wsum[s] >= min(min_w, 0.6 * n)
                        and dist >= t_d and dist_w >= p.dist_weight and post_ok):
                    continue
            elif dist < p.shadow_floor - 0.05 or self.newest - self.logged.get(s, -99) < 20:
                continue
            worst, blocked, blockers = self._competitors(s, hint)
            if not p.commit:
                self.logged[s] = self.newest
                self.shadow.append((self.newest, int(self.clip[s]), st, h, n, float(self.score[s]),
                                    float(self.wsum[s]), dist, dist_w, worst, blocked, post_ok, float(self.rel[s])))
                continue
            if hint is not None and not strict and worst >= p.margin_hint:
                self._commit(s, worst)
            elif not blocked and worst >= (max(p.margin, p.margin_strict) if strict else p.margin):
                self._commit(s, worst)
            elif p.provisional and self.prefix_fn is not None and blockers:
                self._provisional(s, blockers)

    def _provisional(self, s, blockers):
        st, n = self._aligned(s), int(self.n[s])
        if any(min(b, st + n) - max(a, st) > 0.5 * n for a, b in self.prov):
            return
        clips = [int(self.clip[s])] + [int(self.clip[o]) for o in blockers]
        pre = self.prefix_fn(clips)
        if not pre:
            return
        self.prov.append((st, st + n))
        self.prov = self.prov[-20:]
        ev = {'clip': int(self.clip[s]), 'clip_id': self.ix.clip_ids[int(self.clip[s])], 'start_s': st / FPS,
              'commit_s': (self.newest + 1) / FPS, 'end_s': (st + n) / FPS, 'score': float(self.score[s]),
              'margin': 0.0, 'chain': st / FPS - self.last_event_end <= self.p.chain_gap, 'provisional': pre}
        self.events.append(ev)
        if self.on_event:
            self.on_event(ev)

    def required(self, rel):
        """Similarity a clip must reach given the fraction of reliable (speech-dominated) bands it was heard with."""
        p = self.p
        x = min(1.0, max(0.0, (float(rel) - p.rel0) / (1.0 - p.rel0)))
        return p.t_abs + (p.t_clean - p.t_abs) * x

    def hint(self, clips, start_s, until_s=None):
        """Fusion hook: an external (text/ASR) path says one of `clips` starts near start_s.  The clips are tracked
        (proposed if not yet retrieved), need only Params.t_hint, and do not compete with each other."""
        clips = set(int(c) for c in clips)
        st = int(round(start_s * FPS))
        until = int(round((until_s if until_s is not None else start_s + 3.0) * FPS))
        self.hints = [h for h in self.hints if h[2] >= self.newest][-20:] + [(clips, st, until)]
        for c in clips:
            self._propose(c, st, 1.0)

    def _hint_of(self, s):
        st, c = self._aligned(s), int(self.clip[s])
        for clips, hs, until in self.hints:
            if c in clips and abs(st - hs) <= self.p.hint_window and self.newest <= until:
                return clips
        return None

    def _competitors(self, s, hint=None):
        """-> (worst weighted margin over distinguishable competitors (inf if none), blocked by an undecided one)"""
        p = self.p
        k = int(self.dbest[s])
        s0 = self._aligned(s)
        n_s, h_s = int(self.n[s]), int(self.upto[s])
        # committed captions stay competitors while alive: a partial echo of already-captioned audio must lose
        st_all = self.start + self.dbest - p.delta
        ov = np.minimum(s0 + h_s, st_all + self.upto) - np.maximum(s0, st_all)
        al = np.flatnonzero(self.alive & (self.upto > 0) & (self.key != self.key[s])
                            & (self.score >= self.score[s] - p.comp_window)
                            & (ov >= np.minimum(20, 0.3 * np.minimum(n_s, self.n))))
        worst, blocked = float('inf'), False
        blockers = []
        ref_s = self.refs[s]
        for o in al:
            if o == s or (hint is not None and int(self.clip[o]) in hint):
                continue
            s1 = self._aligned(o)
            n_o, h_o, ko = int(self.n[o]), int(self.upto[o]), int(self.dbest[o])
            a, b = max(s0, s1), min(s0 + h_s, s1 + h_o)
            if b - a < min(20, 0.3 * min(n_s, n_o)):
                continue                              # neighbours in a chain, not competitors
            ca, cb, oa, ob = a - s0, b - s0, a - s1, b - s1
            ref_o = self.refs[o][oa:ob]
            wr = np.clip(1.0 - np.einsum('ij,ij->i', ref_s[ca:cb], ref_o), 0.0, 2.0)
            ww = wr * np.minimum(self.w[s, k, ca:cb], self.w[o, ko, oa:ob])
            wsum = float(ww.sum())
            if wsum >= p.comp_weight:
                diff = self.cos[s, k, ca:cb] - self.cos[o, ko, oa:ob]
                mw = float((ww * diff).sum() / wsum)
                worst = min(worst, mw)
                if mw < p.margin:
                    blockers.append(int(o))
                continue
            # the common part does not tell them apart: use the audio only one of them covers
            end_c, end_o = s0 + n_s, s1 + n_o
            if end_o > end_c + 5:                     # competitor is longer: its continuation must fail
                t0 = end_c - s1
                if h_o - t0 < p.post or self._wmean(o, t0, h_o) >= p.t_dist:
                    blocked = True
                    blockers.append(int(o))
            elif end_c > end_o + 5:                   # we are longer: our continuation must match
                t0 = end_o - s0
                if h_s - t0 < p.guard or self._wmean(s, t0, h_s) < p.t_dist:
                    blocked = True
                    blockers.append(int(o))
            elif self.score[o] >= self.score[s]:
                blocked = True
                blockers.append(int(o))
        return worst, blocked, blockers

    def _wmean(self, s, a, b):
        k = int(self.dbest[s])
        w = self.w[s, k, a:b]
        ws = float(w.sum())
        return float((self.cos[s, k, a:b] * w).sum() / ws) if ws > 2 else 0.0

    def _commit(self, s, margin):
        self.comm[s] = True
        start = self._aligned(s)
        n = int(self.n[s])
        end = start + n
        self.spans.append((start, end))
        self.spans = self.spans[-50:]
        self.chain_end, self.chain_part = end, int(self.ix.part[self.clip[s]])
        start_s = start / FPS
        chain = start_s - self.last_event_end <= self.p.chain_gap
        ev = {'clip': int(self.clip[s]), 'clip_id': self.ix.clip_ids[int(self.clip[s])], 'start_s': start_s,
              'commit_s': (self.newest + 1) / FPS, 'end_s': end / FPS, 'score': float(self.score[s]),
              'margin': margin if np.isfinite(margin) else 1.0, 'chain': chain}
        if self.debug:
            al = np.flatnonzero(self.alive)
            al = al[np.argsort(-self.score[al])][:8]
            ev['others'] = [(self.ix.clip_ids[int(self.clip[o])].rsplit('/', 1)[-1], round(float(self.score[o]), 3),
                             self._aligned(o) / FPS, int(self.upto[o]), int(self.n[o]), bool(self.comm[o])) for o in al]
        self.last_event_end = max(self.last_event_end, end / FPS)
        if self.p.bank_prior:
            self._vote_bank(int(self.clip[s]))
        self.events.append(ev)
        if self.on_event:
            self.on_event(ev)
