"""Text writes: per-target state, relocation (design 4-1, 4-2) and bundle/requires planning (4-3). No game writes here.

Write record fields used (KRP2): id, cas, off, len, pre, post, anchor (hex of the first 12 original bytes),
bundle (name|None), requires ([bundle names]), alias_of (write id|None).

State of one location: 'pre' (tested original) / 'post' (our result) / anything else = not a target.
A location that holds the result of an OLDER patch version whose originals are in the backup counts as 'pre' too: the
Target then lists those old rows in .olds, and the installer puts the originals back before it writes the new result.
A write ends with a list of TARGETS (locations that hold pre or post bytes):
    nominal   the KRP position
    recorded  a position from the previous install (state file)
    delta     nominal + a shift already found in the same CAS file
    search    anchor search inside the same CAS file, every full-sha match (duplicates included)
    cross     anchor search in the other CAS files of the same folder (only when few writes are left, time-limited)
status = 'pre' if any target is pre, 'post' if all targets are post, 'other' if there is no target."""
import bisect
import glob
import hashlib
import os
import re
import time

HOW_RANK = {'nominal': 0, 'recorded': 1, 'delta': 2, 'search': 3, 'cross': 4}
MAX_DELTAS = 8
MAX_HITS = 256
CHUNK = 32 << 20

sha256 = lambda b: hashlib.sha256(b).hexdigest()


class Cancelled(Exception):
    pass


class Target:
    __slots__ = ('cas', 'off', 'len', 'state', 'how', 'olds')

    def __init__(self, cas, off, ln, state, how, olds=None):
        self.cas, self.off, self.len, self.state, self.how = cas, off, ln, state, how
        self.olds = olds                  # rows of older results lying here (state 'pre' only after they are undone)

    def key(self):
        return (self.cas, self.off)

    def as_list(self):
        return [self.cas, self.off, self.state, self.how]

    def __repr__(self):
        return 'Target(%s@%d %s %s)' % (self.cas.rsplit('/', 1)[-1], self.off, self.state, self.how)


class WState:
    __slots__ = ('id', 'targets')

    def __init__(self, wid):
        self.id = wid
        self.targets = []

    @property
    def status(self):
        if not self.targets:
            return 'other'
        return 'pre' if any(t.state == 'pre' for t in self.targets) else 'post'

    @property
    def relocated(self):
        return any(t.how != 'nominal' for t in self.targets)

    def pre_targets(self):
        return [t for t in self.targets if t.state == 'pre']

    def post_target(self):
        for t in self.targets:
            if t.state == 'post':
                return t
        return None


def anchor_bytes(w):
    a = w.get('anchor')
    if not a:
        return None
    try:
        b = bytes.fromhex(a)
    except (TypeError, ValueError):
        return None
    return b if len(b) >= 6 else None


_HEADER = re.compile(rb'\x70(?<=\x00[\x00-\x02][\x00-\xff]{2}[\x00-\x1f]\x70)')


def find_anchors(path, anchors, deadline=None, max_hits=MAX_HITS, cancel=None):
    """one sequential pass over a file looking for every anchor. -> ({anchor: [positions]}, complete)"""
    anchors = [a for a in dict.fromkeys(anchors) if a]
    hits = {a: [] for a in anchors}
    if not anchors:
        return hits, True
    keep = max(len(a) for a in anchors) - 1
    # thousands of anchors (a game update moved a lot): nearly all begin with a block header (ulen < 0x030000, code xx70),
    # so one regular-expression pass over those headers replaces thousands of passes
    fast = {a for a in anchors if len(a) == 12 and a[0] == 0 and a[1] <= 2 and a[4] <= 0x1F and a[5] == 0x70}
    if len(fast) < 30:
        fast = set()
    slow = [a for a in anchors if a not in fast]
    with open(path, 'rb') as f:
        base = 0
        tail = b''
        while True:
            if deadline is not None and time.monotonic() > deadline:
                return hits, False
            if cancel is not None and cancel.is_set():
                raise Cancelled()
            data = f.read(CHUNK)
            if not data:
                break
            buf = tail + data if tail else data
            start = base - len(tail)
            if fast:
                for m in _HEADER.finditer(buf):
                    i = m.end() - 6
                    a = buf[i:i + 12]
                    if a in fast and i + 12 > len(tail) and len(hits[a]) < max_hits:
                        hits[a].append(start + i)
            for a in slow:
                lst = hits[a]
                if len(lst) >= max_hits:
                    continue
                i = buf.find(a)
                while i >= 0:
                    if i + len(a) > len(tail):              # matches fully inside the old tail were found last time
                        lst.append(start + i)
                        if len(lst) >= max_hits:
                            break
                    i = buf.find(a, i + 1)
            base += len(data)
            tail = buf[-keep:] if keep else b''
    return hits, True


class TextScanner:
    """scan(writes) -> {id: WState}; also learns per-CAS shifts (self.deltas) used for font inputs."""

    def __init__(self, game_dir, writes, hints=None, relocate=True, cross_seconds=180.0, cross_max=50,
                 progress=None, cancel=None, log=None, undo=None, read_original=None):
        self.undo = {}                    # cas -> [(off, end, row)] older results with a backup
        for r in undo or ():
            self.undo.setdefault(r['cas'], []).append((r['off'], r['off'] + r['len'], r))
        for v in self.undo.values():
            v.sort(key=lambda x: x[:2])
        self.read_original = read_original          # sha256 of the original -> bytes
        self._virtual = {}                # (cas, off, write id) -> [old rows]
        self.game_dir = game_dir
        self.writes = writes
        self.byid = {w['id']: w for w in writes}
        self.hints = hints or {}          # {id: [(cas, off), ...]} from the previous install
        self.relocate = relocate
        self.cross_seconds = cross_seconds
        self.cross_max = cross_max
        self.progress = progress or (lambda stage, done, total: None)
        self.cancel = cancel
        self.log = log or (lambda text: None)
        self.deltas = {}                  # cas -> [shift, ...] most recent first
        self._sizes = {}
        self.stats = dict(nominal=0, recorded=0, delta=0, search=0, cross=0, conflicts=0, cross_timeout=False,
                          search_files=0, search_secs=0.0, missing_cas=[])

    # ---------------------------------------------------------------- helpers
    def path(self, rel):
        return os.path.join(self.game_dir, *rel.split('/'))

    def size(self, rel):
        if rel not in self._sizes:
            try:
                self._sizes[rel] = os.path.getsize(self.path(rel))
            except OSError:
                self._sizes[rel] = None
        return self._sizes[rel]

    def _check_cancel(self):
        if self.cancel is not None and self.cancel.is_set():
            raise Cancelled()

    @staticmethod
    def classify(b, w):
        h = sha256(b)
        return 'post' if h == w['post'] else 'pre' if h == w['pre'] else None

    def _probe(self, f, rel, off, w):
        sz = self.size(rel)
        if off < 0 or sz is None or off + w['len'] > sz:
            return None
        f.seek(off)
        b = f.read(w['len'])
        if len(b) != w['len']:
            return None
        s = self.classify(b, w)
        if s is None and rel in self.undo:
            rows = self._old_rows(rel, off, off + w['len'])
            if rows and sha256(self.with_originals(b, off, rows)) == w['pre']:
                self._virtual[(rel, off, w.get('id'))] = rows
                return 'pre'
        return s

    def _old_rows(self, rel, a, e):
        lst = self.undo[rel]
        i = max(0, bisect.bisect_left(lst, a, key=lambda x: x[0]) - 1)
        out = []
        while i < len(lst) and lst[i][0] < e:
            if lst[i][1] > a:
                out.append(lst[i][2])
            i += 1
        return out

    def with_originals(self, b, off, rows):
        """bytes b of [off, off+len(b)) with the originals of the old rows laid over them"""
        out = bytearray(b)
        for r in rows:
            o = self.read_original(r['pre'])
            s, e = max(off, r['off']), min(off + len(b), r['off'] + r['len'])
            out[s - off:e - off] = o[s - r['off']:e - r['off']]
        return bytes(out)

    def _learn(self, cas, shift):
        lst = self.deltas.setdefault(cas, [])
        if shift in lst:
            lst.remove(shift)
        lst.insert(0, shift)
        del lst[MAX_DELTAS:]

    def _add(self, st, t):
        if t.state == 'pre':
            t.olds = self._virtual.get((t.cas, t.off, st.id))
        for o in st.targets:
            if o.cas == t.cas and o.off == t.off:
                return False
        st.targets.append(t)
        return True

    # ---------------------------------------------------------------- main
    def scan(self):
        t0 = time.monotonic()
        states = {w['id']: WState(w['id']) for w in self.writes}
        probes = {}                          # cas -> [(off, wid, how)]
        for w in self.writes:
            probes.setdefault(w['cas'], []).append((w['off'], w['id'], 'nominal'))
            for cas, off in self.hints.get(w['id'], ()):
                if cas == w['cas'] and off == w['off']:
                    continue
                probes.setdefault(cas, []).append((off, w['id'], 'recorded'))
        total = len(self.writes)
        done = 0
        for cas in sorted(probes):
            self._check_cancel()
            lst = sorted(probes[cas])
            if self.size(cas) is None:
                self.stats['missing_cas'].append(cas)
                done += sum(1 for x in lst if x[2] == 'nominal')
                continue
            with open(self.path(cas), 'rb') as f:
                for off, wid, how in lst:
                    w = self.byid[wid]
                    s = self._probe(f, cas, off, w)
                    if s:
                        self._add(states[wid], Target(cas, off, w['len'], s, how))
                        if how == 'recorded' and cas == w['cas']:
                            self._learn(cas, off - w['off'])
                    if how == 'nominal':
                        done += 1
                        if done % 500 == 0 or done == total:
                            self.progress('scan', done, total)
        self.progress('scan', total, total)
        if self.relocate:
            self._relocate(states)
        self._resolve_conflicts(states)
        for st in states.values():
            for t in st.targets:
                self.stats[t.how] += 1
        self.stats['secs'] = round(time.monotonic() - t0, 2)
        return states

    # ---------------------------------------------------------------- relocation
    def _try_deltas(self, f, cas, pend, states):
        left = []
        for wid in pend:
            w = self.byid[wid]
            for d in list(self.deltas.get(cas, ())):
                s = self._probe(f, cas, w['off'] + d, w)
                if s:
                    self._add(states[wid], Target(cas, w['off'] + d, w['len'], s, 'delta'))
                    self._learn(cas, d)
                    break
            else:
                left.append(wid)
        return left

    def _search_file(self, f, path, cas, wids, states, how, deadline=None):
        """anchor search of wids inside one file; every verified match becomes a target. -> (resolved ids, complete)"""
        amap = {}
        for wid in wids:
            a = anchor_bytes(self.byid[wid])
            if a:
                amap.setdefault(a, []).append(wid)
        if not amap:
            return [], True
        ts = time.monotonic()
        hits, complete = find_anchors(path, list(amap), deadline=deadline, cancel=self.cancel)
        self.stats['search_files'] += 1
        self.stats['search_secs'] += time.monotonic() - ts
        found = []
        for a, poss in hits.items():
            for wid in amap[a]:
                w = self.byid[wid]
                ok = False
                for p in poss:
                    s = self._probe(f, cas, p, w)
                    if s:
                        self._add(states[wid], Target(cas, p, w['len'], s, how))
                        if not ok and cas == w['cas']:
                            self._learn(cas, p - w['off'])
                        ok = True
                if ok:
                    found.append(wid)
        return found, complete

    def _relocate(self, states):
        unresolved = {}
        for w in self.writes:
            if not states[w['id']].targets:
                unresolved.setdefault(w['cas'], []).append(w['id'])
        if not unresolved:
            return
        n = sum(len(v) for v in unresolved.values())
        self.log('정해진 자리에 없는 쓰기 %d곳의 위치를 찾습니다.' % n)
        done = 0
        for cas in sorted(unresolved):
            self._check_cancel()
            pend = sorted(unresolved[cas], key=lambda i: self.byid[i]['off'])
            if self.size(cas) is None:
                continue
            with open(self.path(cas), 'rb') as f:
                pend = self._try_deltas(f, cas, pend, states)
                if pend:                                   # pass 1: one anchor -> shift for the rest
                    got, _ = self._search_file(f, self.path(cas), cas, pend[:1], states, 'search')
                    pend = [i for i in pend if i not in got]
                    pend = self._try_deltas(f, cas, pend, states)
                if pend:                                   # pass 2: every remaining anchor in one read
                    got, _ = self._search_file(f, self.path(cas), cas, pend, states, 'search')
                    pend = [i for i in pend if i not in got]
            unresolved[cas] = pend
            done += 1
            self.progress('relocate', done, len(unresolved))
        left = [i for v in unresolved.values() for i in v]
        if not left:
            return
        if self.cross_seconds <= 0 or len(left) > self.cross_max:
            if len(left) > self.cross_max:
                self.log('위치를 못 찾은 %d곳은 다른 파일까지 찾기에는 많아 건너뜁니다.' % len(left))
            return
        self._cross(left, states)

    def _cross(self, left, states):
        deadline = time.monotonic() + self.cross_seconds
        bydir = {}
        for wid in left:
            if anchor_bytes(self.byid[wid]):
                cas = self.byid[wid]['cas']
                bydir.setdefault(cas.rsplit('/', 1)[0] if '/' in cas else '', []).append(wid)
        for d, wids in sorted(bydir.items()):
            files = sorted(glob.glob(os.path.join(self.path(d) if d else self.game_dir, 'cas_*.cas')))
            own = {os.path.normcase(self.path(self.byid[w]['cas'])) for w in wids}
            for fp in files:
                if not wids:
                    break
                if os.path.normcase(fp) in own:
                    continue
                if time.monotonic() > deadline:
                    self.stats['cross_timeout'] = True
                    self.log('다른 파일 찾기가 시간 상한(%.0f초)에 닿아 멈췄습니다.' % self.cross_seconds)
                    return
                self._check_cancel()
                rel = os.path.relpath(fp, self.game_dir).replace('\\', '/')
                with open(fp, 'rb') as f:
                    got, complete = self._search_file(f, fp, rel, wids, states, 'cross', deadline=deadline)
                wids = [w for w in wids if w not in got]
                if not complete:
                    self.stats['cross_timeout'] = True
                    return

    # ---------------------------------------------------------------- overlaps
    def _resolve_conflicts(self, states):
        """two targets may not overlap. Same range + same pre/post (an alias copy found twice) -> keep the better one.
        Otherwise the lower-ranked (less certain) target is dropped; equal non-nominal ranks drop both."""
        bycas = {}
        for st in states.values():
            for t in st.targets:
                bycas.setdefault(t.cas, []).append((t.off, t.off + t.len, HOW_RANK[t.how], st.id, t))
        drop = set()
        for cas, iv in bycas.items():
            iv.sort(key=lambda x: (x[0], x[2]))
            active = []
            for cur in iv:
                active = [a for a in active if a[1] > cur[0] and id(a[4]) not in drop]
                for a in active:
                    if id(cur[4]) in drop:
                        break
                    if a[3] == cur[3]:
                        continue
                    wa, wc = self.byid[a[3]], self.byid[cur[3]]
                    same = a[0] == cur[0] and a[1] == cur[1] and wa['pre'] == wc['pre'] and wa['post'] == wc['post']
                    if a[2] < cur[2] or (same and a[2] == cur[2]):
                        drop.add(id(cur[4]))
                    elif cur[2] < a[2]:
                        drop.add(id(a[4]))
                    elif a[2] > 0:
                        drop.add(id(a[4]))
                        drop.add(id(cur[4]))
                if id(cur[4]) not in drop:
                    active.append(cur)
        if drop:
            self.stats['conflicts'] = len(drop)
            for st in states.values():
                st.targets = [t for t in st.targets if id(t) not in drop]

    # ---------------------------------------------------------------- other blobs (font inputs)
    def locate_blob(self, cas, off, ln, sha, anchor=None):
        """find bytes with a known sha (e.g. a game font that we read but do not write): nominal -> known shifts of that
        CAS -> anchor search. -> offset or None"""
        if self.size(cas) is None:
            return None
        fake = {'len': ln, 'pre': sha, 'post': sha}
        with open(self.path(cas), 'rb') as f:
            for d in [0] + list(self.deltas.get(cas, ())):
                if self._probe(f, cas, off + d, fake):
                    return off + d
            a = None
            if anchor:
                try:
                    a = bytes.fromhex(anchor)
                except ValueError:
                    a = None
            if a:
                hits, _ = find_anchors(self.path(cas), [a], cancel=self.cancel)
                for p in hits[a]:
                    if self._probe(f, cas, p, fake):
                        return p
        return None


# ==================================================================== planning
REASONS = {'other': '원본과 다름(위치도 못 찾음)', 'bundle': '같은 묶음의 다른 자리가 맞지 않음',
           'old': '이전 판의 한글을 그대로 둠(원본 백업이 없거나 새 묶음을 쓸 수 없음)', 'requires': '선행 묶음이 충족되지 않음', 'build': '조립 결과가 기대값과 다름', 'alias': '사본의 원본 쓰기를 쓸 수 없음'}


def bundle_ranks(writes):
    """bundle -> write-order rank (0 = no prerequisite). Cycles are cut."""
    req = {}
    for w in writes:
        b = w.get('bundle')
        if b:
            req.setdefault(b, set()).update(r for r in (w.get('requires') or ()) if r != b)
    memo = {}

    def rank(b, stack=()):
        if b in memo:
            return memo[b]
        if b in stack or b not in req:
            return 0
        r = 0 if not req[b] else 1 + max(rank(x, stack + (b,)) for x in req[b])
        memo[b] = r
        return r
    for b in req:
        rank(b)
    return memo


def write_rank(w, branks):
    b = w.get('bundle')
    if b:
        return branks.get(b, 0)
    rq = w.get('requires') or ()
    return (1 + max(branks.get(r, 0) for r in rq)) if rq else 0


def order_key(w, branks):
    b = w.get('bundle') or ''
    return (write_rank(w, branks), 1 if b == 'KAIROS' else 0, 0 if b else 1, b, w['cas'], w['off'])


class Plan:
    """ok: ids whose result is wanted (pre -> write, post -> keep). reason: id -> code for the rest.
    bundles: name -> {'members', 'ok', 'bad'}. stranded: post writes whose bundle/prerequisite is not met."""

    def __init__(self, ok, reason, bundles, stranded, unknown_bundles):
        self.ok, self.reason, self.bundles, self.stranded, self.unknown_bundles = ok, reason, bundles, stranded, unknown_bundles

    def bundle_ok(self, name):
        b = self.bundles.get(name)
        return bool(b and b['ok'])


def make_plan(writes, states, build_failed=()):
    byid = {w['id']: w for w in writes}
    members = {}
    for w in writes:
        if w.get('bundle'):
            members.setdefault(w['bundle'], []).append(w['id'])
    unknown = sorted({r for w in writes for r in (w.get('requires') or ()) if r not in members})
    ok = {}
    reason = {}
    for w in writes:
        st = states[w['id']].status
        if st == 'other':
            ok[w['id']] = False
            reason[w['id']] = 'other'
        elif w['id'] in build_failed:
            ok[w['id']] = False
            reason[w['id']] = 'build'
        else:
            ok[w['id']] = True
    changed = True
    while changed:
        changed = False
        bok = {b: all(ok[m] for m in ms) for b, ms in members.items()}
        for w in writes:
            i = w['id']
            if not ok[i]:
                continue
            why = None
            if w.get('bundle') and not bok[w['bundle']]:
                why = 'bundle'
            elif any(not bok.get(r, False) for r in (w.get('requires') or ())):
                why = 'requires'
            elif w.get('alias_of') is not None and states[i].status == 'pre' and states[i].post_target() is None:
                src = byid.get(w['alias_of'])
                if src is None or not ok[src['id']] or states[src['id']].status == 'other':
                    why = 'alias'
            if why:
                ok[i] = False
                reason[i] = why
                changed = True
    bok = {b: all(ok[m] for m in ms) for b, ms in members.items()}
    bundles = {b: {'members': ms, 'ok': bok[b], 'bad': [m for m in ms if not ok[m]]} for b, ms in members.items()}
    okset = {i for i, v in ok.items() if v}
    stranded = sorted(i for i in byid if not ok[i] and states[i].targets and any(t.state == 'post' for t in states[i].targets))
    return Plan(okset, reason, bundles, stranded, unknown)
