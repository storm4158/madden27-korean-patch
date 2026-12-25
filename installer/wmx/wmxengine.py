"""wmxengine.py — 사용자 PC에서 captions.wmx 훑기·적용·되돌리기 (설계 4-1, 4-2, 4-4, 4-6, 5-2).

표준 라이브러리만 사용(Python 3.14: compression.zstd). numpy 불필요.

공개 함수 (WORK_RULES 'WMX' 약속)
    scan(game_dir, wmx_path, relocate=True, progress=None, cancel=None, **opts) -> ScanResult
    apply(game_dir, wmx_path, scan_result, journal, progress=None, cancel=None) -> dict
    revert(game_dir, wmx_path, journal, progress=None, cancel=None, scan_result=None) -> dict

progress(phase: str, done: int, total: int) — phase: 'scan'·'relocate'·'cross'·'apply'·'revert'·'verify'.
cancel — 인자 없는 함수(참이면 취소) 또는 threading.Event 같은 is_set()을 가진 객체.
    scan은 취소되면 WmxCancelled를 던진다. apply/revert는 묶음 경계에서 멈추고 결과 dict의 cancelled=True.

journal 약속: begin(tag), record(cas_abs_path, off, before_bytes), commit(), recover(game_dir).
    엔진의 묶음 순서: record×N → (journal.flush()가 있으면 호출) → 게임 파일 쓰기 → 게임 파일 flush+fsync → commit().
    ※ journal은 첫 게임 파일 쓰기 전에 record가 디스크에 남아 있어야 한다(record 안에서 fsync하거나 flush()로).
    쓰기 도중 예외가 나면 엔진은 commit하지 않고 예외를 그대로 올린다 → 호출자가 journal.recover(game_dir).
"""
from __future__ import annotations

import bisect
import inspect
import os
import sys
import time
from collections import Counter
from dataclasses import dataclass, field

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from wmxformat import WmxFile, fp, xor_bytes, cas_abs  # noqa: E402

PRE, POST, OTHER, MISSING = 0, 1, 2, 3
STATE_NAMES = {PRE: 'pre', POST: 'post', OTHER: 'other', MISSING: 'missing'}

# 조정값 (설계 목표: 훑기 10초대, 적용 2분 이내)
READ_GAP = 64 << 10          # 이 간격 이하로 떨어진 행은 한 번에 읽는다
READ_SPAN = 16 << 20         # 한 번에 읽는 최대 구간
BATCH_BYTES = 4 << 20        # 일지 묶음(쓰기 바이트)
SEARCH_BLOCK = 64 << 20      # 표지 검색 때 읽는 블록
SEARCH_WINDOW = 32 << 20     # 먼저 표본 앞뒤 이만큼만 찾기
SAMPLES = 8                  # 재배치 한 차례에 표지 검색할 표본 수
SAMPLES_FIRST = 4            # 첫 차례 표본 수(대개 거리 하나로 끝남)
MAX_ROUNDS = 8               # CAS 하나당 표지 검색 차례 상한
MAX_DELTAS_TRY = 8           # 자리마다 대 보는 이동 거리 수 상한
ANCHOR_MAX_HITS = 256        # 표지가 이보다 많이 나오면 그 표지는 버림
CAS_SEARCH_SECONDS = 60.0    # CAS 하나당 표지 검색 시간 상한
CROSS_MAX_ROWS = 500         # 다른 CAS 검색은 남은 수가 이 이하일 때만
CROSS_SECONDS = 180.0        # 다른 CAS 검색 시간 상한(설계: 약 3분)


class WmxCancelled(Exception):
    pass


def _is_cancel(cancel) -> bool:
    if cancel is None:
        return False
    if hasattr(cancel, 'is_set'):
        return bool(cancel.is_set())
    return bool(cancel())


@dataclass
class ScanResult:
    """훑기 결과.

    state[i]  : 행 i의 상태(PRE/POST/OTHER/MISSING). 재배치된 행은 대상 중 PRE가 하나라도 있으면 PRE, 아니면 POST.
    reloc[i]  : 재배치된 행만. [(cas_rel, off, state), ...] — 정해진 자리 대신 쓰는(또는 이미 적용된) 실제 자리들.
                같은 원본이 여러 곳이면 여러 개(설계 4-2-3).
    deltas    : {cas_rel: [이동 거리, ...]} 이번 훑기에서 찾은 거리(자주 쓰인 순).
    summary   : 요약 dict (rows, pre, post, other, missing, relocated_rows, relocated_targets, cross_cas_rows,
                bytes_pre, bytes_post, cas_files, cas_missing, seconds, search_seconds, per_cas …)
    """
    wmx_table_sha: str
    rows: int
    cas: list
    state: bytearray
    reloc: dict = field(default_factory=dict)
    deltas: dict = field(default_factory=dict)
    summary: dict = field(default_factory=dict)

    def targets(self, i: int, w: WmxFile):
        """행 i가 실제로 다룰 자리들 [(cas_rel, off, state)]. OTHER/MISSING이면 빈 목록."""
        if i in self.reloc:
            return self.reloc[i]
        st = self.state[i]
        if st in (PRE, POST):
            return [(self.cas[w.cas_idx[i]], w.off[i], st)]
        return []

    def rows_in(self, st: int):
        return [i for i in range(self.rows) if self.state[i] == st]

    def relocations(self, w: WmxFile | None = None):
        """설치 상태 파일용: [[행, 원래 cas, 원래 위치, 실제 cas, 실제 위치, 상태], ...] (JSON 가능)."""
        out = []
        for i, tg in sorted(self.reloc.items()):
            for rel, off, st in tg:
                if w is not None:
                    out.append([i, self.cas[w.cas_idx[i]], int(w.off[i]), rel, off, STATE_NAMES[st]])
                else:
                    out.append([i, None, None, rel, off, STATE_NAMES[st]])
        return out


# ---------------------------------------------------------------- 읽기 도우미

def _iter_rows(fh, size: int, w: WmxFile, rows, delta: int = 0):
    """rows(위치 순)를 가까운 것끼리 묶어 읽고 (i, data)를 낸다(위치 = 정해진 자리 + delta).
    파일 끝을 넘으면 data가 짧다."""
    rows = list(rows)
    k = 0
    n = len(rows)
    off = _Shifted(w.off, delta) if delta else w.off
    ln = w.len
    while k < n:
        i = rows[k]
        s = off[i]
        e = s + ln[i]
        j = k + 1
        while j < n:
            ii = rows[j]
            if off[ii] - e > READ_GAP or off[ii] + ln[ii] - s > READ_SPAN:
                break
            e = max(e, off[ii] + ln[ii])
            j += 1
        fh.seek(s)
        buf = fh.read(e - s)
        mv = memoryview(buf)
        for t in range(k, j):
            ii = rows[t]
            p = off[ii] - s
            yield ii, mv[p:p + ln[ii]]
        k = j


class _Shifted:
    __slots__ = ('a', 'd')

    def __init__(self, a, d):
        self.a = a
        self.d = d

    def __getitem__(self, i):
        return self.a[i] + self.d


def _read_at(fh, size, off, length):
    if off < 0 or off + length > size:
        return None
    fh.seek(off)
    d = fh.read(length)
    return d if len(d) == length else None


class _Claims:
    """CAS별로 이미 차지된 구간(겹침 방지)."""

    def __init__(self):
        self.d: dict[str, list] = {}

    def add(self, rel, s, e):
        lst = self.d.setdefault(rel, [])
        bisect.insort(lst, (s, e))

    def free(self, rel, s, e) -> bool:
        lst = self.d.get(rel)
        if not lst:
            return True
        k = bisect.bisect_left(lst, (s, e))
        if k < len(lst) and lst[k][0] < e:
            return False
        if k > 0 and lst[k - 1][1] > s:
            return False
        return True


class _ChunkCache:
    def __init__(self, w: WmxFile):
        self.w = w
        self.ci = -1
        self.raw = None
        self.fh = open(w.path, 'rb')

    def get(self, ci):
        if ci != self.ci:
            self.raw = self.w.read_chunk_raw(ci, self.fh)
            self.ci = ci
        return self.raw

    def row_xor(self, i):
        return self.w.row_xor(self.get(self.w.row_chunk[i]), i)

    def close(self):
        self.fh.close()


# ---------------------------------------------------------------- 재배치

def _search_anchors(fh, size, pats: dict, deadline: float, windows: dict | None = None):
    """파일에서 표지(12B) 위치를 찾는다. pats: {표지: [키,...]}.
    windows: {표지: (lo, hi)} 이면 그 표지는 그 구간 안에서만 찾고, 어느 구간에도 안 걸치는 블록은 읽지 않는다.
    반환 {표지: [위치,...]} (너무 흔하면 None)."""
    hits = {a: [] for a in pats}
    dead = set()
    ov = 11
    pos = 0
    prev_tail = b''
    prev_end = -1
    while pos < size:
        if time.time() > deadline:
            break
        bend = min(size, pos + SEARCH_BLOCK)
        if windows is not None:
            act = [a for a in pats if a not in dead and windows[a][0] < bend and windows[a][1] > pos - ov]
            if not act:
                pos = bend
                prev_tail = b''
                continue
        else:
            act = [a for a in pats if a not in dead]
        if prev_end != pos:
            prev_tail = b''
        fh.seek(pos)
        blk = fh.read(bend - pos)
        if not blk:
            break
        data = prev_tail + blk
        base = pos - len(prev_tail)
        for a in act:
            h = hits[a]
            if windows is not None:
                lo = max(0, windows[a][0] - base)
                hi = min(len(data), windows[a][1] - base)
            else:
                lo, hi = 0, len(data)
            p = data.find(a, lo, hi)
            while p >= 0:
                if base + p not in h:
                    h.append(base + p)
                if len(h) > ANCHOR_MAX_HITS:
                    dead.add(a)
                    break
                p = data.find(a, p + 1, hi)
        prev_tail = data[-ov:]
        pos += len(blk)
        prev_end = pos
    for a in dead:
        hits[a] = None
    return hits


def _check_at(fh, size, w, i, off):
    d = _read_at(fh, size, off, w.len[i])
    if d is None:
        return None
    f = fp(d)
    if f == w.pre(i):
        return PRE
    if f == w.post(i):
        return POST
    return None


def _post_anchor(cc: _ChunkCache, w, i):
    return w.post_anchor(cc.row_xor(i), i)


def _pick_samples(rem, k, pre_count, w):
    """남은 행에서 고르게 k개(계획 안에서 원본 지문이 하나뿐인 행 우선)."""
    uniq = [i for i in rem if pre_count[w.pre(i)] == 1]
    src = uniq if uniq else rem
    if len(src) <= k:
        return list(src)
    step = len(src) / k
    return [src[int(t * step)] for t in range(k)]


def _relocate_cas(fh, size, rel, w, rem, st, reloc, claims, deltas_out, cc, pre_count, budget_end, amb):
    """같은 CAS 안 재배치. rem: OTHER 행 목록(위치 순). 찾은 행은 st/reloc 갱신. 남은 행 목록을 돌려준다."""
    known = Counter()
    rounds = 0
    searched = False
    while rem:
        # 1) 이미 찾은 거리 대 보기
        if known:
            dl = [d for d, _ in known.most_common(MAX_DELTAS_TRY)]
            for d in dl:
                cand = [i for i in rem if 0 <= w.off[i] + d and w.off[i] + d + w.len[i] <= size
                        and claims.free(rel, w.off[i] + d, w.off[i] + d + w.len[i])]
                hit = set()
                for i, data in _iter_rows(fh, size, w, cand, d):
                    if len(data) != w.len[i]:
                        continue
                    f = fp(data)
                    s = PRE if f == w.pre(i) else POST if f == w.post(i) else None
                    o = w.off[i] + d
                    e = o + w.len[i]
                    if s is not None and claims.free(rel, o, e):
                        reloc[i] = [(rel, o, s)]
                        st[i] = s
                        claims.add(rel, o, e)
                        known[d] += 1
                        hit.add(i)
                if hit:
                    rem = [i for i in rem if i not in hit]
                if not rem:
                    break
        if not rem or rounds >= MAX_ROUNDS or time.time() > budget_end:
            break
        # 2) 표본 표지 검색
        rounds += 1
        samples = _pick_samples(rem, SAMPLES_FIRST if rounds == 1 else SAMPLES, pre_count, w)
        pre_p, post_p, win = {}, {}, {}
        for i in samples:
            lo, hi = w.off[i] - SEARCH_WINDOW, w.off[i] + w.len[i] + SEARCH_WINDOW
            for a, want, dst in ((w.anchor(i), PRE, pre_p), (_post_anchor(cc, w, i), POST, post_p)):
                dst.setdefault(a, []).append((i, want))
                o = win.get(a)
                win[a] = (min(lo, o[0]), max(hi, o[1])) if o else (lo, hi)
        searched = True
        # 단계: 원본 표지(근처) → 결과 표지(근처) → 둘 다(파일 전체). 새 거리를 얻으면 멈춤.
        both = {a: list(v) for a, v in pre_p.items()}
        for a, ks in post_p.items():
            both.setdefault(a, []).extend(ks)
        got, new = {}, {}
        for pats, wins in ((pre_p, win), (post_p, win), (both, None)):
            g, new = _learn(fh, size, rel, w, pats, _search_anchors(fh, size, pats, budget_end, wins), claims, known)
            for i, ps in g.items():
                got.setdefault(i, set()).update(ps)
            if new:
                break
        if not new:
            amb.update(i for i in got if len(got[i]) > 1)
            break
        for d, v in new.items():
            known[d] += v
    if known:
        deltas_out[rel] = [d for d, _ in known.most_common()]
    return rem, searched


def _learn(fh, size, rel, w, pats, hits, claims, known):
    """표지 위치 → 지문 확인된 후보 → 새로 배운 거리 {거리: 표}."""
    got = {}
    for a, keys in pats.items():
        ps = hits.get(a)
        if not ps:
            continue
        for i, want in keys:
            for p in ps:
                if p == w.off[i] or not claims.free(rel, p, p + w.len[i]):
                    continue
                s = _check_at(fh, size, w, i, p)
                if s == want:
                    got.setdefault(i, set()).add(p)
    # 거리 배우기: 후보가 하나뿐인 표본의 거리, 또는 표본 둘 이상이 같이 가리키는 거리.
    # 후보가 여럿인 표본(같은 원본이 CAS 안 여러 곳)은 거리 합의가 없으면 쓰지 않는다 —
    # 시험한 상태에서도 표식 없는 같은 바이트 사본이 따로 있기 때문(the development notes 참고).
    votes = Counter()
    for i, ps in got.items():
        for d in {p - w.off[i] for p in ps}:
            votes[d] += 1
    new = set()
    for i, ps in got.items():
        ds = {p - w.off[i] for p in ps}
        if len(ds) == 1:
            new |= ds
        else:
            new |= {d for d in ds if votes[d] >= 2}
    new -= set(known)
    return got, {d: votes[d] for d in new}


def _relocate_cross(game_dir, w, rem_by_cas, st, reloc, claims, deltas_out, cc, pre_count, deadline, progress):
    """같은 꾸러미 폴더의 다른 CAS 파일에서 찾기(남은 수가 적을 때만, 시간 상한)."""
    by_dir: dict[str, list] = {}
    for c, rows in rem_by_cas.items():
        rel = w.cas[c]
        by_dir.setdefault(rel.rsplit('/', 1)[0], []).append((c, rows))
    found_rows = 0
    for d, groups in by_dir.items():
        if time.time() > deadline:
            break
        absdir = cas_abs(game_dir, d)
        try:
            names = sorted(n for n in os.listdir(absdir) if n.lower().endswith('.cas'))
        except OSError:
            continue
        # 표본 (그룹당 최대 4)
        pats = {}
        samp = {}
        for c, rows in groups:
            sm = _pick_samples(rows, 4, pre_count, w)
            samp[c] = sm
            for i in sm:
                pats.setdefault(w.anchor(i), []).append((i, PRE))
                pats.setdefault(_post_anchor(cc, w, i), []).append((i, POST))
        learned = []   # (src c, dst rel, delta)
        cands = {}     # 행 → {(dst rel, 위치, 상태)}
        for nm in names:
            if time.time() > deadline:
                break
            drel = d + '/' + nm
            p = cas_abs(game_dir, drel)
            try:
                size = os.path.getsize(p)
                fh = open(p, 'rb')
            except OSError:
                continue
            with fh:
                src_set = {w.cas[c] for c, _ in groups}
                hits = _search_anchors(fh, size, pats, deadline)
                for a, keys in pats.items():
                    for pos in hits.get(a) or []:
                        for i, want in keys:
                            if drel in src_set and drel == w.cas[w.cas_idx[i]]:
                                continue   # 같은 CAS는 이미 했음
                            s = _check_at(fh, size, w, i, pos)
                            if s == want and claims.free(drel, pos, pos + w.len[i]):
                                cands.setdefault(i, set()).add((drel, pos, s))
            if progress:
                progress('cross', names.index(nm) + 1, len(names))
        for i, cs in cands.items():
            if len(cs) != 1 or i in reloc:
                continue      # 여러 곳이면 모호 — 쓰지 않음
            drel, pos, s = next(iter(cs))
            if claims.free(drel, pos, pos + w.len[i]):
                claims.add(drel, pos, pos + w.len[i])
                reloc[i] = [(drel, pos, s)]
                st[i] = s
                found_rows += 1
                learned.append((w.cas_idx[i], drel, pos - w.off[i]))
        # 배운 (원래 CAS → 다른 CAS, 거리)로 나머지 확인
        for c, rows in groups:
            maps = Counter((drel, dl) for (sc, drel, dl) in learned if sc == c)
            if not maps:
                continue
            for (drel, dl), _ in maps.most_common(MAX_DELTAS_TRY):
                p = cas_abs(game_dir, drel)
                try:
                    size = os.path.getsize(p)
                    fh = open(p, 'rb')
                except OSError:
                    continue
                with fh:
                    for i in rows:
                        if i in reloc:
                            continue
                        o = w.off[i] + dl
                        e = o + w.len[i]
                        if not claims.free(drel, o, e):
                            continue
                        s = _check_at(fh, size, w, i, o)
                        if s is not None:
                            claims.add(drel, o, e)
                            reloc[i] = [(drel, o, s)]
                            st[i] = s
                            found_rows += 1
                deltas_out.setdefault('%s -> %s' % (w.cas[c], drel), []).append(dl)
    return found_rows


# ---------------------------------------------------------------- 훑기

def scan(game_dir, wmx_path, relocate=True, progress=None, cancel=None, *, wmx: WmxFile | None = None,
         cross=True, cross_max_rows=CROSS_MAX_ROWS, cross_seconds=CROSS_SECONDS,
         cas_search_seconds=CAS_SEARCH_SECONDS) -> ScanResult:
    t0 = time.time()
    w = wmx or WmxFile(wmx_path)
    n = w.rows
    st = bytearray([OTHER]) * n
    reloc: dict = {}
    deltas: dict = {}
    claims = _Claims()
    total_bytes = sum(w.len)
    done_bytes = 0
    per_cas = {}
    cas_missing = []
    pending_reloc = []   # (c, rows)
    # 1) 정해진 자리 판정 — CAS마다 한 번 열고 위치 순
    for c in sorted(w.cas_rows):
        if _is_cancel(cancel):
            raise WmxCancelled()
        i0, i1 = w.cas_rows[c]
        rel = w.cas[c]
        path = cas_abs(game_dir, rel)
        try:
            size = os.path.getsize(path)
            fh = open(path, 'rb')
        except OSError:
            for i in range(i0, i1):
                st[i] = MISSING
            cas_missing.append(rel)
            per_cas[rel] = {'rows': i1 - i0, 'missing': True}
            done_bytes += sum(w.len[i0:i1])
            continue
        cnt = Counter()
        with fh:
            for i, data in _iter_rows(fh, size, w, range(i0, i1)):
                if len(data) == w.len[i]:
                    f = fp(data)
                    if f == w.pre(i):
                        st[i] = PRE
                    elif f == w.post(i):
                        st[i] = POST
                if st[i] != OTHER:
                    claims.add(rel, w.off[i], w.off[i] + w.len[i])
                cnt[st[i]] += 1
        per_cas[rel] = {'rows': i1 - i0, 'pre': cnt[PRE], 'post': cnt[POST], 'other': cnt[OTHER]}
        if cnt[OTHER]:
            pending_reloc.append((c, [i for i in range(i0, i1) if st[i] == OTHER]))
        done_bytes += sum(w.len[i0:i1])
        if progress:
            progress('scan', done_bytes, total_bytes)
    t_scan = time.time() - t0
    # 2) 재배치 — 같은 CAS 안
    ts = time.time()
    cross_rows = 0
    searched_cas = 0
    if relocate and pending_reloc:
        pre_count = Counter(w.pre(i) for i in range(n))
        cc = _ChunkCache(w)
        amb = set()
        try:
            rem_by_cas = {}
            for k, (c, rows) in enumerate(pending_reloc):
                if _is_cancel(cancel):
                    raise WmxCancelled()
                rel = w.cas[c]
                path = cas_abs(game_dir, rel)
                size = os.path.getsize(path)
                with open(path, 'rb') as fh:
                    rem, searched = _relocate_cas(fh, size, rel, w, rows, st, reloc, claims, deltas, cc,
                                                  pre_count, time.time() + cas_search_seconds, amb)
                searched_cas += searched
                per_cas[rel]['relocated'] = len(rows) - len(rem)
                if rem:
                    rem_by_cas[c] = rem
                if progress:
                    progress('relocate', k + 1, len(pending_reloc))
            # 3) 다른 CAS (남은 수가 적을 때만)
            left = sum(len(r) for r in rem_by_cas.values())
            if cross and 0 < left <= cross_max_rows:
                cross_rows = _relocate_cross(game_dir, w, rem_by_cas, st, reloc, claims, deltas, cc, pre_count,
                                             time.time() + cross_seconds, progress)
        finally:
            cc.close()
    t_search = time.time() - ts
    cnt = Counter(st)
    amb_left = sum(1 for i in amb if st[i] == OTHER) if relocate and pending_reloc else 0
    bytes_pre = 0
    bytes_post = 0
    for i in range(n):
        if st[i] == PRE:
            bytes_pre += w.len[i]
        elif st[i] == POST:
            bytes_post += w.len[i]
    summary = {
        'rows': n, 'pre': cnt[PRE], 'post': cnt[POST], 'other': cnt[OTHER], 'missing': cnt[MISSING],
        'relocated_rows': len(reloc), 'relocated_targets': sum(len(v) for v in reloc.values()),
        'cross_cas_rows': cross_rows, 'ambiguous_rows': amb_left,
        'bytes_pre': bytes_pre, 'bytes_post': bytes_post,
        'cas_files': len(w.cas), 'cas_missing': cas_missing, 'cas_searched': searched_cas,
        'seconds': round(time.time() - t0, 2), 'scan_seconds': round(t_scan, 2),
        'search_seconds': round(t_search, 2),
        'target_build': w.meta.get('target_build'), 'game_version': w.meta.get('game_version'),
        'per_cas': per_cas,
    }
    return ScanResult(wmx_table_sha=w.table_sha, rows=n, cas=list(w.cas), state=st, reloc=reloc,
                      deltas=deltas, summary=summary)


# ---------------------------------------------------------------- 쓰기 공통

class _Handles:
    def __init__(self, game_dir, mode):
        self.game_dir = game_dir
        self.mode = mode
        self.h = {}
        self.dirty = set()

    def get(self, rel):
        f = self.h.get(rel)
        if f is None:
            if len(self.h) >= 16:
                self.sync()
                for r in list(self.h):
                    self.h.pop(r)[0].close()
            p = cas_abs(self.game_dir, rel)
            f = open(p, self.mode)
            self.h[rel] = (f, os.path.getsize(p))
            return self.h[rel]
        return f

    def sync(self):
        for rel in list(self.dirty):
            f = self.h[rel][0]
            f.flush()
            os.fsync(f.fileno())
        self.dirty.clear()

    def close(self):
        self.sync()
        for f, _ in self.h.values():
            f.close()
        self.h.clear()


class _Backup:
    """가린 행(WMX2)의 원본 행 백업. 파일: b'WMXB1' + u32 수 + [u16 경로 길이, 경로, u64 위치, u32 길이, 바이트]...
    키 = (cas 상대 경로, 실제 위치). 저장은 임시 파일 → fsync → 바꾸기."""
    MAGIC = b'WMXB1'

    def __init__(self, path):
        self.path = path
        self.d = {}
        self.dirty = False
        if path and os.path.exists(path):
            import struct
            with open(path, 'rb') as f:
                data = f.read()
            if data[:5] != self.MAGIC:
                raise ValueError('자막 표식 백업 파일 형식이 아닙니다: %s' % path)
            n = struct.unpack_from('<I', data, 5)[0]
            p = 9
            for _ in range(n):
                pl = struct.unpack_from('<H', data, p)[0]
                rel = data[p + 2:p + 2 + pl].decode('utf-8')
                off, ln = struct.unpack_from('<QI', data, p + 2 + pl)
                q = p + 2 + pl + 12
                self.d[(rel, off)] = data[q:q + ln]
                p = q + ln

    def get(self, rel, off):
        return self.d.get((rel, off))

    def put(self, rel, off, b):
        if self.d.get((rel, off)) != b:
            self.d[(rel, off)] = bytes(b)
            self.dirty = True

    def save(self):
        if not self.dirty:
            return
        import struct
        os.makedirs(os.path.dirname(os.path.abspath(self.path)), exist_ok=True)
        tmp = self.path + '.tmp'
        with open(tmp, 'wb') as f:
            f.write(self.MAGIC + struct.pack('<I', len(self.d)))
            for (rel, off), b in sorted(self.d.items()):
                r = rel.encode('utf-8')
                f.write(struct.pack('<H', len(r)) + r + struct.pack('<QI', off, len(b)) + b)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, self.path)
        self.dirty = False


class JournalExplainer:
    """옛 일지(0.2.0·0.2.1: 쓰기 전 바이트만 있음)의 한 구역에 대해 '다른 쪽' 바이트를 계산한다.
    (cas, 위치, 쓰기 전) → None 또는 {'after', 'after_sha', 'redo'}. redo = 되돌리기 도중이었음(원본 쪽으로 마저 감)."""

    def __init__(self, wmx_path):
        self.w = w = WmxFile(wmx_path)
        self.loc = {(w.cas_idx[i], w.off[i]): i for i in range(w.rows)}
        self.cas = {c: k for k, c in enumerate(w.cas)}
        self.byfp = {}
        for i in range(w.rows):
            for f in (w.pre(i), w.post(i)):
                self.byfp[f] = -1 if f in self.byfp else i

    def __call__(self, rel, off, before):
        w = self.w
        f = fp(before)
        i = self.loc.get((self.cas.get(rel), off))
        if i is None or f not in (w.pre(i), w.post(i)):
            i = self.byfp.get(f, -1)              # 옮겨진 자리: 지문이 하나뿐일 때만
        if i < 0 or w.len[i] != len(before):
            return None
        x = w.row_xor(w.read_chunk_raw(w.row_chunk[i]), i)
        if f == w.pre(i):
            return dict(after=w.make_new(before, x, i), after_sha=None, redo=False)
        if w.is_masked(i):
            return dict(after=None, after_sha=None, redo=True)
        return dict(after=xor_bytes(before, x), after_sha=None, redo=True)


def _write_pass(game_dir, w: WmxFile, sr: ScanResult, journal, progress, cancel, mode, backup_path=None):
    """mode 'apply': PRE 자리를 결과로. mode 'revert': POST 자리를 원본으로."""
    t0 = time.time()
    want_state = PRE if mode == 'apply' else POST
    hs = _Handles(game_dir, 'r+b')
    res = {'mode': mode, 'written': 0, 'bytes_written': 0, 'already': 0, 'changed_since_scan': 0,
           'xor_mismatch': 0, 'open_fail': 0, 'skipped_other': 0, 'batches': 0, 'cancelled': False,
           'verify_ok': 0, 'verify_fail': 0, 'masked_written': 0, 'masked_no_backup': 0}
    bk = _Backup(backup_path) if backup_path else None
    for i in range(w.rows):
        if sr.state[i] in (OTHER, MISSING):
            res['skipped_other'] += 1
    batch = []          # (rel, off, before, after, expect_fp)
    batch_bytes = 0
    written = []        # (rel, off, len, expect_fp)
    try:
        rec_after = 'after' in inspect.signature(journal.record).parameters
    except (TypeError, ValueError):
        rec_after = False
    journal.begin('wmx-' + mode)
    total = sum(w.len)
    done = 0
    open_fail = set()

    def flush_batch():
        nonlocal batch, batch_bytes
        if not batch:
            return
        if bk is not None:
            bk.save()       # 가린 행의 원본 백업은 그 행을 쓰기 전에 디스크에
        for rel, off, before, after, efp in batch:
            if rec_after:
                journal.record(cas_abs(game_dir, rel), off, before, after=after, redo=mode == 'revert')
            else:
                journal.record(cas_abs(game_dir, rel), off, before)
        if hasattr(journal, 'flush'):
            journal.flush()
        for rel, off, before, after, efp in batch:
            f, _ = hs.get(rel)
            f.seek(off)
            f.write(after)
            hs.dirty.add(rel)
            written.append((rel, off, len(after), efp))
        hs.sync()
        journal.commit()
        res['written'] += len(batch)
        res['bytes_written'] += batch_bytes
        res['batches'] += 1
        batch = []
        batch_bytes = 0

    wf = open(w.path, 'rb')
    try:
        for ci, (r0, rn, raw_n, boff, bsize) in enumerate(w.chunks):
            need = [i for i in range(r0, r0 + rn) if sr.state[i] == want_state or
                    (i in sr.reloc and any(t[2] == want_state for t in sr.reloc[i]))]
            if need:
                raw = w.read_chunk_raw(ci, wf)
                for i in need:
                    x = w.row_xor(raw, i)
                    for rel, off, tst in sr.targets(i, w):
                        if tst != want_state:
                            if tst in (PRE, POST):
                                res['already'] += 1
                            continue
                        if rel in open_fail:
                            res['open_fail'] += 1
                            continue
                        try:
                            f, size = hs.get(rel)
                        except OSError:
                            open_fail.add(rel)
                            res['open_fail'] += 1
                            continue
                        cur = _read_at(f, size, off, w.len[i])
                        if cur is None:
                            res['changed_since_scan'] += 1
                            continue
                        fc = fp(cur)
                        src_fp, dst_fp = (w.pre(i), w.post(i)) if mode == 'apply' else (w.post(i), w.pre(i))
                        if fc == dst_fp:
                            res['already'] += 1
                            continue
                        if fc != src_fp:
                            res['changed_since_scan'] += 1
                            continue
                        if w.is_masked(i):
                            # 가린 행: 적용은 원본을 백업에 남긴 뒤, 되돌리기는 백업으로만
                            if bk is None:
                                res['masked_no_backup'] += 1
                                continue
                            if mode == 'apply':
                                new = w.make_new(cur, x, i)
                                if fp(new) != dst_fp:
                                    res['xor_mismatch'] += 1
                                    continue
                                bk.put(rel, off, cur)
                            else:
                                new = bk.get(rel, off)
                                if new is None or fp(new) != dst_fp or fp(w.make_new(new, x, i)) != src_fp:
                                    res['masked_no_backup'] += 1
                                    continue
                            res['masked_written'] += 1
                        else:
                            new = xor_bytes(cur, x)
                            if fp(new) != dst_fp:
                                res['xor_mismatch'] += 1
                                continue
                        batch.append((rel, off, cur, new, dst_fp))
                        batch_bytes += len(new)
                        if batch_bytes >= BATCH_BYTES:
                            flush_batch()
                            if _is_cancel(cancel):
                                res['cancelled'] = True
                                break
                    if res['cancelled']:
                        break
            else:
                for i in range(r0, r0 + rn):
                    for _t in sr.targets(i, w):
                        if _t[2] != want_state:
                            res['already'] += 1
            done += raw_n
            if progress:
                progress(mode, done, total)
            if res['cancelled']:
                break
            if _is_cancel(cancel):
                flush_batch()
                res['cancelled'] = True
                break
        flush_batch()
    finally:
        wf.close()
        hs.close()
    # 확인: 쓴 곳 전부 다시 읽어 지문 대조
    tv = time.time()
    hr = _Handles(game_dir, 'rb')
    try:
        for k, (rel, off, ln, efp) in enumerate(written):
            f, size = hr.get(rel)
            d = _read_at(f, size, off, ln)
            if d is not None and fp(d) == efp:
                res['verify_ok'] += 1
            else:
                res['verify_fail'] += 1
            if progress and k % 20000 == 0:
                progress('verify', k, len(written))
    finally:
        hr.close()
    res['verify_seconds'] = round(time.time() - tv, 2)
    res['seconds'] = round(time.time() - t0, 2)
    return res


def apply(game_dir, wmx_path, scan_result: ScanResult, journal, progress=None, cancel=None, *,
          wmx: WmxFile | None = None, backup_path: str | None = None) -> dict:
    """훑기 결과의 PRE 자리(재배치 포함)에 XOR을 써서 결과로 만든다. 쓰기 직전 다시 원본 지문 확인.
    backup_path: 가린 행(WMX2, 약 260행·0.7 MB)의 원본 행을 남길 파일. 없으면 가린 행은 쓰지 않고
    masked_no_backup으로 센다(되돌릴 수 없는 쓰기를 하지 않기 위해)."""
    w = wmx or WmxFile(wmx_path)
    if scan_result.wmx_table_sha != w.table_sha or scan_result.rows != w.rows:
        raise ValueError('훑기 결과가 이 wmx 파일의 것이 아닙니다')
    return _write_pass(game_dir, w, scan_result, journal, progress, cancel, 'apply', backup_path)


def revert(game_dir, wmx_path, journal, progress=None, cancel=None, scan_result: ScanResult | None = None, *,
           wmx: WmxFile | None = None, backup_path: str | None = None) -> dict:
    """결과 지문과 같은 자리(재배치 포함)만 다시 XOR → 원본 지문 확인 후 쓴다. 나머지는 건드리지 않는다.
    가린 행은 apply 때의 backup_path 파일로만 되돌린다(없으면 masked_no_backup, 그 자리는 결과 그대로)."""
    w = wmx or WmxFile(wmx_path)
    sr = scan_result
    if sr is None or sr.wmx_table_sha != w.table_sha:
        sr = scan(game_dir, wmx_path, relocate=True, progress=progress, cancel=cancel, wmx=w)
    res = _write_pass(game_dir, w, sr, journal, progress, cancel, 'revert', backup_path)
    res['scan_summary'] = {k: v for k, v in sr.summary.items() if k != 'per_cas'}
    return res


def _main(argv=None):
    """읽기 전용 훑기만: py -3.14 wmxengine.py scan <게임 폴더> <captions.wmx> [--no-relocate] [--json 출력]"""
    import argparse
    import json
    ap = argparse.ArgumentParser()
    ap.add_argument('cmd', choices=['scan'])
    ap.add_argument('game_dir')
    ap.add_argument('wmx')
    ap.add_argument('--no-relocate', action='store_true')
    ap.add_argument('--no-cross', action='store_true')
    ap.add_argument('--json')
    a = ap.parse_args(argv)
    w = WmxFile(a.wmx)
    sr = scan(a.game_dir, a.wmx, relocate=not a.no_relocate, wmx=w, cross=not a.no_cross)
    s = dict(sr.summary)
    s['deltas'] = sr.deltas
    if a.json:
        s['relocations'] = sr.relocations(w)
        s['other_rows'] = [[i, w.cas[w.cas_idx[i]], int(w.off[i])] for i in sr.rows_in(OTHER)]
        with open(a.json, 'w', encoding='utf-8') as f:
            json.dump(s, f, ensure_ascii=False, indent=1)
    s.pop('per_cas', None)
    print(json.dumps(s, ensure_ascii=False, indent=1))


if __name__ == '__main__':
    _main()
