"""Installing a new text.krp over the results of an OLDER patch version. Pure planning, no file access.

The old results are neither the original nor the new result, so a plain scan would skip them. When the old bytes are
certainly ours (their hash is in the state table / the previous text.krp) and the originals are in the backup, the
installer puts the originals back and then writes the new result. This module decides which locations take part:

  * a bundle changes version as a whole. If the new version of a bundle cannot be written (a member has no backup, a
    member was changed by the game, an assembly mismatch) and the old version is still complete, the bundle and the
    texts that need it stay OLD - never half old, half new.
  * while a bundle such as BASE (the fonts) is exchanged, everything that needs it is put back to English first and
    written again afterwards, so an interruption never leaves text on top of the wrong font.

row = dict(id, cas, off, len, pre, post, bundle, requires, pa): a location known to have received our result."""
from . import textcore


class Upgrade:
    """olds: rows whose old result lies in the game now. keep: keys that stay old. undo: rows to put back to the original
    before writing. again: [(write, target)] current results that are put back and re-written around a bundle exchange.
    old_bundles: bundles that stay in their old version. plan / states: the write plan that follows from it."""
    def __init__(self):
        self.olds, self.undo, self.again = [], [], []
        self.keep, self.old_bundles = set(), set()
        self.plan = self.states = None


def key(r):
    return (r['cas'], r['off'], r['post'])


def _effective(states, keep):
    """states without the targets that would need an old result which stays"""
    if not keep:
        return states
    out = {}
    for i, st in states.items():
        if any(t.olds and any(key(r) in keep for r in t.olds) for t in st.targets):
            n = textcore.WState(i)
            n.targets = [t for t in st.targets if not (t.olds and any(key(r) in keep for r in t.olds))]
            st = n
        out[i] = st
    return out


def decide(writes, states, olds, known, held, have, build_failed=()):
    """olds: rows with an old result present; known: every known row; held: keys of rows whose result is present (moved
    ones included); have: {sha of original: backup readable}."""
    u = Upgrade()
    u.olds = olds
    if not olds:
        u.states, u.plan = states, textcore.make_plan(writes, states, build_failed)
        return u
    by_loc = {}
    for r in known:
        by_loc.setdefault((r['cas'], r['off']), []).append(r)
    old_keys = {key(r) for r in olds}
    members = {}
    for r in known:
        if r.get('bundle'):
            members.setdefault(r['bundle'], set()).add((r['cas'], r['off']))
    req = {}
    for r in list(known) + list(writes):
        if r.get('bundle'):
            req.setdefault(r['bundle'], set()).update(q for q in (r.get('requires') or ()) if q != r['bundle'])
    # new write that replaces an old row
    repl = {}
    for w in writes:
        for t in states[w['id']].targets:
            for r in t.olds or ():
                repl.setdefault(key(r), []).append(w)

    def intact(b):
        """the old version of bundle b is complete in the game"""
        old = newer = False
        for loc in members.get(b, ()):
            rows = by_loc[loc]
            h = [r for r in rows if key(r) in held]
            if not h:
                return False
            if any(key(r) in old_keys for r in h):
                old = True
            elif len({r['post'] for r in rows}) > 1:
                newer = True
        return bool(members.get(b)) and not (old and newer)

    changing = {r['bundle'] for r in olds if r.get('bundle')}
    changing |= {w['bundle'] for ws in repl.values() for w in ws if w.get('bundle')}
    ok_old = {b: intact(b) for b in set(members) | changing}
    stay = u.old_bundles
    keep = u.keep

    def bundle_and_reqs(r):
        return set(r.get('requires') or ()) | ({r['bundle']} if r.get('bundle') else set())

    while True:
        keep |= {key(r) for r in olds if r.get('bundle') in stay}
        st = _effective(states, keep)
        plan = textcore.make_plan(writes, st, build_failed)
        more = {b for b in changing if b not in stay and ok_old[b] and not plan.bundle_ok(b)}
        for r in olds:
            if not have.get(r['pre']):            # cannot be put back: what it stands on must not change either
                more |= {b for b in bundle_and_reqs(r) if b in changing and b not in stay and ok_old[b]}
        for b in list(stay | more):               # an old bundle needs its old prerequisites
            more |= {q for q in req.get(b, ()) if q in changing and q not in stay and ok_old.get(q)}
        more -= stay
        if more:
            stay |= more
            continue
        # single old rows: leave them old when the new result is not possible but the ground they stand on is unchanged
        n0 = len(keep)
        for r in olds:
            k = key(r)
            if k in keep:
                continue
            if not have.get(r['pre']):
                keep.add(k)
                continue
            ws = repl.get(k)
            if not ws or all(w['id'] in plan.ok for w in ws):
                continue                          # replaced by the new result, or no longer part of the patch
            if all(b in stay or (b not in changing and ok_old.get(b)) for b in bundle_and_reqs(r)):
                keep.add(k)
        if len(keep) == n0:
            break
    u.states, u.plan = st, plan
    u.undo = [r for r in olds if key(r) not in keep]
    # bundles that are really exchanged -> everything (current results too) that needs them goes back and comes again
    ex = {b for b in changing if b not in stay and plan.bundle_ok(b)}
    grow = True
    while grow:
        more = {b for b, q in req.items() if b not in ex and b not in stay and q & ex}
        grow = bool(more)
        ex |= more
    for w in writes:
        if w['id'] in plan.ok and bundle_and_reqs(w) & ex:
            u.again += [(w, t) for t in st[w['id']].targets if t.state == 'post' and have.get(w['pre'])]
    # current results without a usable new bundle are fine when they stand on a bundle that stays old
    byid = {w['id']: w for w in writes}
    def stands(b, seen=()):
        """bundle b is whole in the game, in the version that everything around it has"""
        if b in stay or plan.bundle_ok(b):
            return True
        return b not in changing and ok_old.get(b, False) and b not in seen and \
            all(stands(q, seen + (b,)) for q in req.get(b, ()))
    plan.stranded = [i for i in plan.stranded
                     if not (bundle_and_reqs(byid[i]) and all(stands(b) for b in bundle_and_reqs(byid[i])))]
    left = {r['pre'] for r in olds if key(r) in keep}
    for i, why in plan.reason.items():
        if why == 'other' and byid[i]['pre'] in left:
            plan.reason[i] = 'old'
    return u
