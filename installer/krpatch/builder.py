"""Building the new streams (never touches the game files: reads original regions, writes into the work dir).

Job kinds (run in worker processes):
  write     pdiff / cdiff / ftc / font writes: original region -> payload P0 -> P1 -> blocks per recipe
  bgfa_prep R15 BGFA writes: produce the raw entries that need zopfli(15) as files
  zop       one zopfli(15) entry (the long CPU part; scheduled longest-first)
  bgfa_fin  assemble the BGFA write from the zopfli results
Every job writes work/streams/<id>.bin and returns its sha256."""
import hashlib
import heapq
import os
import time
import traceback
from concurrent.futures import ProcessPoolExecutor, wait, FIRST_COMPLETED

from . import blocks, diffs, nested, oodle as _oodle, sysinfo

sha256 = lambda b: hashlib.sha256(b).hexdigest()


class Ctx:
    """picklable context shared by all jobs. writes_by_id holds the RELOCATED records (cas/off = where the original
    bytes are now), so font inputs that point at a write follow the relocation too."""
    def __init__(self, game_dir, dll, seg_paths, work, backup_dir, manifest_fonts=None, writes_by_id=None):
        self.game_dir = game_dir
        self.dll = dll
        self.seg_paths = seg_paths
        self.work = work
        self.backup_dir = backup_dir
        self.fonts = manifest_fonts
        self.writes = writes_by_id or {}

    def cas_path(self, rel):
        return os.path.join(self.game_dir, *rel.split('/'))

    def stream_path(self, wid):
        return os.path.join(self.work, 'streams', '%05d.bin' % wid)


def read_region(path, off, ln):
    with open(path, 'rb') as f:
        f.seek(off)
        b = f.read(ln)
    if len(b) != ln:
        raise IOError('short read %s @%d' % (path, off))
    return b


def read_original(ctx, rec):
    """original bytes of a write region: from the game file, or from the backup when the region is already patched."""
    b = read_region(ctx.cas_path(rec['cas']), rec['off'], rec['len'])
    if sha256(b) == rec['pre']:
        return b
    if ctx.backup_dir:
        from .backup import BlobStore
        st = BlobStore(ctx.backup_dir)
        if st.has(rec['pre']):
            return st.read(rec['pre'])
    raise ValueError('원본 구역을 찾을 수 없습니다(write %d)' % rec['id'])


def seg_read(ctx, ref, sub=None):
    seg, off, ln = ref
    if sub is not None:
        off += sub[0]
        ln = sub[1]
    return read_region(ctx.seg_paths[seg], off, ln)


def _decode_orig(ctx, rec, ok):
    orig = read_original(ctx, rec)
    ob, _ = blocks.parse(orig)
    P0 = blocks.decode(orig, ob, ok)
    return orig, ob, P0


def font_inputs(ctx, which=None):
    """{name: ttf bytes} for the font recipe, read from the target (RES fonts + original font regions).
    With `which`, only the inputs that fontchain.needed_inputs(which, recipe) names are read (W3 request 3): a changed
    Kairos region must not make the BASE fonts (body/title) fail, and vice versa."""
    out = {}
    ok = _oodle.LazyOodle(ctx.dll)
    names = None
    if which is not None:
        from . import fontchain
        fn = getattr(fontchain, 'needed_inputs', None)
        if fn is not None:
            names = set(fn(which, ctx.fonts['recipe']))
    for name, src in ctx.fonts['inputs'].items():
        if names is not None and name not in names:
            continue
        if 'write' in src:
            rec = ctx.writes[src['write']]
            orig = read_original(ctx, rec)
            ob, _ = blocks.parse(orig)
            out[name] = blocks.decode(orig, ob, ok)
        else:
            s = read_region(ctx.cas_path(src['cas']), src['off'], src['len'])
            if sha256(s) != src['sha']:
                raise ValueError('게임 폰트 원본 해시 불일치: %s' % name)
            ob, _ = blocks.parse(s)
            out[name] = blocks.decode(s, ob, ok)[:src['osz']]
    return out


def new_payload(ctx, rec, P0):
    m = rec['m']
    if m == 'pdiff':
        return diffs.pdiff_apply(P0, seg_read(ctx, rec['d']))
    if m == 'cdiff':
        return diffs.cdiff_apply(P0, seg_read(ctx, rec['d']))
    if m == 'ftc':
        F0, n0 = nested.ftc_split(P0)
        F1 = diffs.cdiff_apply(F0, seg_read(ctx, rec['d']))
        ftc = nested.ftc_build(F1, rec['ftc']['k'], rec['ftc']['r'])
        if len(ftc) != n0:
            raise ValueError('ftc size %d != %d' % (len(ftc), n0))
        return ftc + P0[n0:]
    if m == 'font':
        from . import fontchain
        which = rec['font']
        ttf = fontchain.build(which, font_inputs(ctx, which), os.path.join(ctx.work, 'font_' + which), ctx.fonts['recipe'])
        exp = ctx.fonts['outputs'][which]['sha']
        if sha256(ttf) != exp:
            raise ValueError('폰트 재조립 결과 해시 불일치(%s)' % which)
        return ttf + b'\0' * (rec['plen'] - len(ttf))
    # new assembly methods (e.g. the Kairos floor font, W3) live in fontchain: new_payload(ctx, rec, P0) -> payload bytes
    from . import fontchain
    hook = getattr(fontchain, 'new_payload', None)
    if hook is not None:
        return hook(ctx, rec, P0)
    raise ValueError('unknown method %s' % m)


def _finish(ctx, rec, orig, ob, P1, ok):
    if len(P1) != rec['plen']:
        raise ValueError('payload length %d != %d' % (len(P1), rec['plen']))
    s = blocks.encode(orig, ob, P1, rec['recipe'], rec['tail'], ok)
    if len(s) != rec['len']:
        raise ValueError('stream length %d != %d' % (len(s), rec['len']))
    h = sha256(s)
    p = ctx.stream_path(rec['id'])
    with open(p + '.part', 'wb') as f:
        f.write(s)
    os.replace(p + '.part', p)
    return h


def _bgfa_entries(ctx, rec, P0):
    """yields (item_index, k, d0, info0, e0, raw1) for the changed entries"""
    bg = rec['bgfa']
    for ii, (p0, n0, ents) in enumerate(bg['items']):
        d0 = P0[p0:p0 + n0]
        info0 = nested.bgfa_parse(d0)
        for k, a, n in ents:
            e0 = info0['entries'][k]
            raw0 = nested.bgfa_entry_raw(d0, e0)
            raw1 = diffs.cdiff_apply(raw0, seg_read(ctx, rec['d'], (a, n))) if a is not None else raw0
            yield ii, k, d0, info0, e0, raw1


def zpath(ctx, wid, ii, k):
    return os.path.join(ctx.work, 'z', '%05d_%03d_%05d.raw' % (wid, ii, k))


def job(args):
    kind, ctx, payload = args
    t0 = time.time()
    try:
        ok = _oodle.LazyOodle(ctx.dll)
        if kind == 'zop':
            path, it = payload
            raw = open(path, 'rb').read()
            z = nested.zopfli_zlib(raw, it)
            with open(path + '.z.part', 'wb') as f:
                f.write(z)
            os.replace(path + '.z.part', path + '.z')
            return dict(kind=kind, path=path, ok=True, secs=time.time() - t0, peak=sysinfo.peak_memory()[1], pid=os.getpid())
        rec = payload
        orig, ob, P0 = _decode_orig(ctx, rec, ok)
        if kind == 'write':
            h = _finish(ctx, rec, orig, ob, new_payload(ctx, rec, P0), ok)
            return dict(kind=kind, id=rec['id'], sha=h, ok=h == rec['post'], secs=time.time() - t0,
                        peak=sysinfo.peak_memory()[1], pid=os.getpid())
        if kind == 'bgfa_prep':
            tasks = []
            os.makedirs(os.path.join(ctx.work, 'z'), exist_ok=True)
            for ii, k, d0, info0, e0, raw1 in _bgfa_entries(ctx, rec, P0):
                if e0['flag'] & 1:
                    p = zpath(ctx, rec['id'], ii, k)
                    with open(p, 'wb') as f:
                        f.write(raw1)
                    tasks.append((p, len(raw1)))
            return dict(kind=kind, id=rec['id'], tasks=tasks, ok=True, secs=time.time() - t0,
                        peak=sysinfo.peak_memory()[1], pid=os.getpid())
        if kind == 'bgfa_fin':
            newp = {}
            infos = {}
            for ii, k, d0, info0, e0, raw1 in _bgfa_entries(ctx, rec, P0):
                infos[ii] = (d0, info0)
                if e0['flag'] & 1:
                    z = open(zpath(ctx, rec['id'], ii, k) + '.z', 'rb').read()
                    newp.setdefault(ii, {})[k] = (z, len(raw1))
                else:
                    newp.setdefault(ii, {})[k] = (raw1, len(raw1))
            blobs = bytearray()
            for ii in range(len(rec['bgfa']['items'])):
                d0, info0 = infos[ii]
                blobs += nested.bgfa_rebuild(d0, info0, newp[ii])
            P1 = diffs.cdiff_apply(P0 + bytes(blobs), seg_read(ctx, rec['d'], rec['bgfa']['resid']))
            h = _finish(ctx, rec, orig, ob, P1, ok)
            return dict(kind=kind, id=rec['id'], sha=h, ok=h == rec['post'], secs=time.time() - t0,
                        peak=sysinfo.peak_memory()[1], pid=os.getpid())
        raise ValueError('bad job kind %s' % kind)
    except Exception as ex:
        return dict(kind=kind, id=(payload.get('id') if isinstance(payload, dict) else None), ok=False,
                    error='%s: %s' % (type(ex).__name__, ex), tb=traceback.format_exc(), secs=time.time() - t0,
                    peak=sysinfo.peak_memory()[1], pid=os.getpid())


def plan_jobs(recs):
    """initial jobs as (priority, size) -> longest first inside each tier"""
    out = []
    for r in recs:
        if r['m'] == 'bgfa':
            out.append(((1, -r['len']), ('bgfa_prep', r)))
        elif r['m'] == 'ftc':
            out.append(((0, -r['len']), ('write', r)))
        elif r['m'] == 'font':
            out.append(((0, -r['len']), ('write', r)))
        else:
            out.append(((3, -r['len']), ('write', r)))
    return out


def run(ctx, recs, workers=None, progress=None, cancel=None, inline=False):
    """Build every record. -> dict(results={id: sha}, failures=[...], peaks={pid: bytes}, secs)
    progress(done, total, text) is called in the calling thread."""
    workers = workers or os.cpu_count() or 4
    os.makedirs(os.path.join(ctx.work, 'streams'), exist_ok=True)
    byid = {r['id']: r for r in recs}
    heap = []
    seq = 0
    for pr, jb in plan_jobs(recs):
        heapq.heappush(heap, (pr, seq, jb))
        seq += 1
    pend_z = {}            # wid -> outstanding zop count
    total = len(recs)
    done_writes = 0
    results = {}
    failures = []
    peaks = {}
    t0 = time.time()

    def handle(res):
        nonlocal done_writes, seq
        peaks[res['pid']] = max(peaks.get(res['pid'], 0), res.get('peak') or 0)
        if not res['ok']:
            failures.append(res)
            if res['kind'] in ('write', 'bgfa_fin', 'bgfa_prep'):
                done_writes += 1
            return
        k = res['kind']
        if k == 'bgfa_prep':
            wid = res['id']
            if not res['tasks']:
                heapq.heappush(heap, ((0, 0), seq, ('bgfa_fin', byid[wid])))
                seq += 1
            pend_z[wid] = len(res['tasks'])
            for p, n in res['tasks']:
                heapq.heappush(heap, ((0, -n), seq, ('zop', (p, 15))))
                seq += 1
        elif k == 'zop':
            wid = int(os.path.basename(res['path'])[:5])
            pend_z[wid] -= 1
            if pend_z[wid] == 0:
                heapq.heappush(heap, ((0, 1), seq, ('bgfa_fin', byid[wid])))
                seq += 1
        else:
            results[res['id']] = res['sha']
            done_writes += 1
        if progress:
            progress(done_writes, total, '')

    if inline or workers == 1:
        while heap:
            if cancel and cancel.is_set():
                raise KeyboardInterrupt
            _, _, (kind, payload) = heapq.heappop(heap)
            handle(job((kind, ctx, payload)))
    else:
        with ProcessPoolExecutor(workers) as ex:
            inflight = {}
            while heap or inflight:
                if cancel and cancel.is_set():
                    for f in inflight:
                        f.cancel()
                    raise KeyboardInterrupt
                while heap and len(inflight) < workers + 2:
                    _, _, (kind, payload) = heapq.heappop(heap)
                    inflight[ex.submit(job, (kind, ctx, payload))] = kind
                dn, _ = wait(list(inflight), timeout=0.5, return_when=FIRST_COMPLETED)
                for f in dn:
                    inflight.pop(f)
                    handle(f.result())
    return dict(results=results, failures=failures, peaks=peaks, secs=time.time() - t0)
