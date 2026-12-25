"""Streaming detector for the inaudible commentary ID marker (watermark), 2026-12-16.

Marker: 64-FSK in 15.0-18.15 kHz (bin k = 15000 + 50 k Hz), 6 symbols of 20 ms
starting at the clip's first voiced 20 ms frame; symbol j = RS(6,3)/GF(64) codeword symbol j XOR SCR[j]; the 3 data
symbols carry an 18-bit ID (wm_id).  Level about -25 dB re the clip's speech RMS.

Detector (same rules as the reference detector in sim_fsk.py, but causal and incremental):
  - downmixed loopback at the device rate (48 kHz normally; any rate >= 40 kHz works: window = rate/50 samples so the
    bin spacing is exactly 50 Hz), Hann window of one symbol (20 ms), hop = 5 ms
  - per-bin whitening by the trailing 1 s mean (exclusive), smoothed over 9 bins, floored at 0.3 x the band mean
  - per frame: argmax bin + dominance (best / second best whitened power)
  - candidate start i0 (hop index): frames i0, i0+4, ..., i0+20; gate = dominance > 1.5 in >= 5 of the 6 symbols
  - RS decode: exact (0 corrections) or 1 symbol corrected
  - hits of the same ID within 100 ms form one marker; the first hit is emitted at once (lowest latency), and once more
    if a later hit of the same marker decodes cleaner (1 -> 0 corrections, flag 'upgrade')
  - 2026-12-23: further 1-corrected hits of a marker are emitted too, flag 'repeat' with the number of hits so far and
    their best confidence: a right read is mostly seen on 2-3 neighbouring hops, a wrong one on a single hop
Emits Detection(wm_id, start_s (marker start = speech start, stream seconds), conf_db, n_corrected, ...).
CPU: one batched rfft per push (200 frames/s) + a few array ops; the RS decoder only runs on gated candidates.
"""
import itertools
from dataclasses import dataclass, field

import numpy as np

SCR = (0x15, 0x2A, 0x33, 0x0C, 0x39, 0x26, 0x1B, 0x2D)
NS = 6

# ---------------------------------------------------------------- RS(n,3) over GF(64) (copy of watermark/rs64.py)
_PRIM = 0x43
_EXP = [0] * 128
_LOG = [0] * 64
_x = 1
for _i in range(63):
    _EXP[_i] = _x
    _LOG[_x] = _i
    _x <<= 1
    if _x & 64:
        _x ^= _PRIM
for _i in range(63, 128):
    _EXP[_i] = _EXP[_i - 63]
_PTS = [_EXP[j] for j in range(63)]


def _mul(a, b):
    return 0 if a == 0 or b == 0 else _EXP[_LOG[a] + _LOG[b]]


def _inv(a):
    return _EXP[63 - _LOG[a]]


def _lagrange(pos):
    """basis[j][i]: coefficient of value i (at PTS[pos[i]]) for the evaluation at PTS[j], j < NS, plus x = 0."""
    out = []
    for xj in [_PTS[j] for j in range(NS)] + [0]:
        row = []
        for i, pi in enumerate(pos):
            num = den = 1
            for k, pk in enumerate(pos):
                if k != i:
                    num = _mul(num, xj ^ _PTS[pk])
                    den = _mul(den, _PTS[pi] ^ _PTS[pk])
            row.append(_mul(num, _inv(den)))
        out.append(row)
    return out


_COMBOS = list(itertools.combinations(range(NS), 3))
_BASIS = {c: _lagrange(c) for c in _COMBOS}


def rs_encode(idv, n=NS):
    d = [(idv >> 12) & 63, (idv >> 6) & 63, idv & 63]
    out = []
    for j in range(n):
        a = _PTS[j]
        out.append(d[0] ^ _mul(d[1], a) ^ _mul(d[2], _mul(a, a)))
    return out


def _to_id(cw):
    """codeword (evaluations at PTS[0..]) -> 18-bit id (coefficients c0 c1 c2)."""
    b = _BASIS[(0, 1, 2)]
    c0 = 0
    for i in range(3):
        c0 ^= _mul(cw[i], b[NS][i])
    a, bb = _PTS[0], _PTS[1]
    ya, yb = cw[0] ^ c0, cw[1] ^ c0
    det = _mul(a, _mul(bb, bb)) ^ _mul(bb, _mul(a, a))
    c1 = _mul(_mul(ya, _mul(bb, bb)) ^ _mul(yb, _mul(a, a)), _inv(det))
    c2 = _mul(_mul(a, yb) ^ _mul(bb, ya), _inv(det))
    return (c0 << 12) | (c1 << 6) | c2


def rs_decode(rx, max_err=1):
    """-> (id, n_corrected) or None.  Unique: RS(6,3) has distance 4, so <= 1 error decodes unambiguously."""
    for pos in ([(0, 1, 2)] if max_err == 0 else _COMBOS):
        b = _BASIS[pos]
        cw = []
        for j in range(NS):
            acc = 0
            for i, p in enumerate(pos):
                acc ^= _mul(rx[p], b[j][i])
            cw.append(acc)
        d = sum(1 for u, v in zip(cw, rx) if u != v)
        if d <= max_err:
            return _to_id(cw), d
    return None


# ---------------------------------------------------------------- detector
@dataclass
class Detection:
    wm_id: int
    start_s: float           # marker start (= first voiced frame of the clip), stream seconds
    at_s: float              # stream time when the decode was available (end of the last symbol frame)
    n_corrected: int
    conf_db: float           # mean dominance of the 6 symbol frames, dB (best / second-best whitened bin)
    min_dom_db: float
    upgrade: bool = False    # a cleaner decode of a marker already emitted
    syms: list = field(default_factory=list)
    hits: int = 1            # hops on which this marker (same ID) was decoded so far
    repeat: bool = False     # one more 1-corrected hit of a marker already emitted (hits / conf_db updated only)


class WmDetector:
    def __init__(self, rate=48000, f0=15000.0, dom=1.5, whiten_s=1.0, max_err=1, min_gate=5, merge_hops=20):
        if rate < 40000:
            raise ValueError(f'marker band needs >= 40 kHz audio, got {rate}')
        self.rate = int(rate)
        self.N = int(round(rate / 50.0))          # one symbol = 20 ms; 50 Hz bins
        self.hop = rate / 200.0                   # 5 ms (float; frame k starts at round(k * hop))
        self.step = 4                             # hops per symbol
        self.bin0 = int(round(f0 / (rate / self.N)))
        self.win = np.hanning(self.N).astype(np.float32)
        self.dom_gate, self.max_err, self.min_gate = float(dom), int(max_err), int(min_gate)
        self.W = int(round(whiten_s * 200))
        self.merge = merge_hops
        self.buf = np.zeros(0, np.float32)
        self.buf0 = 0                             # absolute sample index of buf[0]
        self.nsamp = 0                            # samples pushed so far
        self.k = 0                                # next frame to compute
        self.R = 64                               # ring of per-frame results
        self.am = np.zeros(self.R, np.int16)
        self.ldom = np.zeros(self.R, np.float32)  # log dominance
        self.hist = np.zeros((self.W, 64), np.float64)
        self.hsum = np.zeros(64, np.float64)
        self.hn = 0
        self.kern = np.ones(9) / 9.0
        self.recent = []                          # [wm_id, first i0, last i0, best n_corr, hits, best conf_db]
        self.gated = 0
        self.decodes = 0

    def _frame_start(self, k):
        return int(round(k * self.hop))

    def push(self, x):
        """x: mono float32 block at self.rate.  -> list of Detection."""
        x = np.asarray(x, np.float32).ravel()
        self.nsamp += len(x)
        self.buf = np.concatenate([self.buf, x]) if len(self.buf) else x.copy()
        k1 = self.k
        while self._frame_start(k1) + self.N <= self.nsamp:
            k1 += 1
        if k1 == self.k:
            return []
        ks = np.arange(self.k, k1)
        st = np.array([self._frame_start(k) for k in ks]) - self.buf0
        fr = self.buf[st[:, None] + np.arange(self.N)[None, :]] * self.win
        E = np.abs(np.fft.rfft(fr, axis=1)[:, self.bin0:self.bin0 + 64]) ** 2
        # whitening: trailing W-frame mean (exclusive), sequential over the few new frames
        Z = np.empty_like(E)
        for r in range(len(ks)):
            if self.hn:
                mean = self.hsum / min(self.hn, self.W)
            else:
                mean = E[r]
            ms = np.convolve(np.pad(mean, 4, mode='edge'), self.kern, mode='valid')
            ms = np.maximum(ms, 0.3 * ms.mean())
            Z[r] = E[r] / (ms + 1e-14)
            j = self.hn % self.W
            if self.hn >= self.W:
                self.hsum -= self.hist[j]
            self.hist[j] = E[r]
            self.hsum += E[r]
            self.hn += 1
        top2 = np.partition(Z, -2, axis=1)[:, -2:]
        am = np.argmax(Z, axis=1)
        ld = np.log(np.max(top2, axis=1) / (np.min(top2, axis=1) + 1e-20) + 1e-20)
        self.am[ks % self.R] = am
        self.ldom[ks % self.R] = ld
        self.k = k1
        # drop consumed samples (keep what the next frame needs)
        keep = self._frame_start(self.k) - self.buf0
        if keep > 0:
            self.buf = self.buf[keep:]
            self.buf0 += keep
        return self._scan(ks)

    def _scan(self, ks):
        out = []
        span = self.step * (NS - 1)
        lg = np.log(self.dom_gate)
        i0s = ks - span
        i0s = i0s[i0s >= 0]
        if not len(i0s):
            return out
        idx = (i0s[:, None] + self.step * np.arange(NS)[None, :]) % self.R
        good = self.ldom[idx] > lg
        cnt = good.sum(1)
        for i0, row, c in zip(i0s.tolist(), idx, cnt.tolist()):
            if c < self.min_gate:
                continue
            self.gated += 1
            rx = [int(self.am[r]) ^ SCR[j] for j, r in enumerate(row)]
            res = rs_decode(rx, 0 if c == NS and self.max_err == 0 else self.max_err)
            if res is None:
                continue
            wid, ncorr = res
            self.decodes += 1
            lds = self.ldom[row]
            ev = None
            for e in self.recent:
                if e[0] == wid and i0 - e[2] <= self.merge:
                    ev = e
                    break
            at_s = (self._frame_start(i0 + span) + self.N) / self.rate
            det = Detection(wid, self._frame_start(i0) / self.rate, at_s, ncorr,
                            float(10 * np.log10(np.e) * lds.mean()), float(10 * np.log10(np.e) * lds.min()),
                            syms=rx)
            if ev is None:
                self.recent = [e for e in self.recent if i0 - e[2] <= 400][-16:] + [[wid, i0, i0, ncorr, 1,
                                                                                               det.conf_db]]
                out.append(det)
            else:
                ev[2] = i0
                ev[4] += 1
                ev[5] = max(ev[5], det.conf_db)
                det.hits = ev[4]
                if ncorr < ev[3]:
                    ev[3] = ncorr
                    det.upgrade = True
                    out.append(det)
                elif ev[3] == 1:
                    det.repeat, det.conf_db = True, ev[5]
                    out.append(det)
        return out


class WmTable:
    """wm_ids.tsv (clip_id, wm_id, bank, first_voiced_ms, n_frames[, status]) -> wm_id: list of entries.  Re-read when
    the file changes (it may still be growing); a missing file or unknown IDs are simply ignored.  With a `status`
    column only 'marked' and 'alias' rows are loaded (unmarked:<reason> clips carry no marker); extra columns are
    ignored."""

    def __init__(self, path):
        self.path = path
        self.mtime = None
        self.map = {}
        self.reload()

    def reload(self):
        import os
        try:
            m = os.path.getmtime(self.path)
        except (OSError, TypeError):
            return False
        if m == self.mtime:
            return False
        d = {}
        try:
            with open(self.path, encoding='utf-8-sig') as f:
                head = f.readline().rstrip('\r\n').split('\t')
                ci, wi = head.index('clip_id'), head.index('wm_id')
                fi = head.index('first_voiced_ms') if 'first_voiced_ms' in head else -1
                ni = head.index('n_frames') if 'n_frames' in head else -1
                si = head.index('status') if 'status' in head else -1
                for line in f:
                    r = line.rstrip('\r\n').split('\t')
                    if len(r) <= max(ci, wi):
                        continue
                    if si >= 0 and (si >= len(r) or r[si].split(':', 1)[0].strip() not in ('marked', 'alias')):
                        continue
                    try:
                        wid = int(r[wi], 0)
                        fv = float(r[fi]) if fi >= 0 and fi < len(r) and r[fi] else 0.0
                        nf = int(float(r[ni])) if ni >= 0 and ni < len(r) and r[ni] else 0
                    except ValueError:
                        continue
                    d.setdefault(wid, []).append((r[ci], fv, nf))
        except (OSError, ValueError):
            return False                # half-written file: keep the old table, try again later
        self.mtime = m
        self.map = d
        return True

    def get(self, wm_id):
        return self.map.get(wm_id)

    def __len__(self):
        return len(self.map)
