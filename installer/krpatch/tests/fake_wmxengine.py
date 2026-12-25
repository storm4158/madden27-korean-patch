"""Stand-in for W2's wmx.wmxengine with the same call pattern (begin once, record/flush/write/commit per batch of 2,
result keys written/already/skipped_other/cancelled, progress(phase, done, total)), used by the unit tests.
'wmx' file = JSON {"rows": [[cas, off, len, pre, post, xor_hex], ...]}. No relocation."""
import hashlib
import json
import os

sha = lambda b: hashlib.sha256(b).hexdigest()


class ScanResult:
    def __init__(self, states, summary):
        self.states = states
        self.summary = summary


def _rows(wmx_path):
    with open(wmx_path, encoding='utf-8') as f:
        return json.load(f)['rows']


def cas_paths(wmx_path):
    return sorted({r[0] for r in _rows(wmx_path)})


def _p(game_dir, rel):
    return os.path.join(game_dir, *rel.split('/'))


def scan(game_dir, wmx_path, relocate=True, progress=None, cancel=None):
    rows = _rows(wmx_path)
    states = []
    for i, (cas, off, ln, pre, post, x) in enumerate(rows):
        try:
            with open(_p(game_dir, cas), 'rb') as f:
                f.seek(off)
                h = sha(f.read(ln))
        except OSError:
            h = None
        states.append('pre' if h == pre else 'post' if h == post else 'other')
        if progress:
            progress('scan', i + 1, len(rows))
    s = dict(rows=len(rows), pre=states.count('pre'), post=states.count('post'), other=states.count('other'), missing=0,
             relocated_rows=0)
    return ScanResult(states, s)


def _write_pass(game_dir, rows, states, want, journal, progress, cancel, mode):
    res = dict(written=0, already=0, skipped_other=states.count('other'), changed_since_scan=0, cancelled=False,
               verify_fail=0, open_fail=0)
    journal.begin('captions:' + mode)
    todo = [r for r, s in zip(rows, states) if s == want]
    res['already'] = sum(1 for s in states if s in ('pre', 'post') and s != want)
    for k in range(0, len(todo), 2):
        batch = todo[k:k + 2]
        for cas, off, ln, pre, post, x in batch:
            p = _p(game_dir, cas)
            with open(p, 'rb') as f:
                f.seek(off)
                b = f.read(ln)
                journal.record(p, off, b, after=bytes(a ^ c for a, c in zip(b, bytes.fromhex(x))), redo=mode == 'revert')
        journal.flush()
        for cas, off, ln, pre, post, x in batch:
            p = _p(game_dir, cas)
            with open(p, 'r+b') as f:
                f.seek(off)
                b = f.read(ln)
                f.seek(off)
                f.write(bytes(a ^ c for a, c in zip(b, bytes.fromhex(x))))
            res['written'] += 1
        journal.commit()
        if progress:
            progress(mode, k + len(batch), len(todo))
        if cancel is not None and cancel.is_set():
            res['cancelled'] = True
            break
    return res


def apply(game_dir, wmx_path, scan_result, journal, progress=None, cancel=None):
    return _write_pass(game_dir, _rows(wmx_path), scan_result.states, 'pre', journal, progress, cancel, 'apply')


def revert(game_dir, wmx_path, journal, progress=None, cancel=None, scan_result=None):
    sr = scan_result or scan(game_dir, wmx_path)
    return _write_pass(game_dir, _rows(wmx_path), sr.states, 'post', journal, progress, cancel, 'revert')
