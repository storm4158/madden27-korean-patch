"""Shipped diff formats (pure Python).

pdiff (positional, same length):  repeated  [u32 off][u32 n][n bytes]            -> replace bytes in place
cdiff (copy/literal):             repeated  'C' [u32 src][u32 n]  |  'L' [u32 n][n bytes]
                                  -> output = concatenation of source slices and literals

make_* functions are used by make_krp.py (this PC only); apply_* by the installer."""
import struct

_II = struct.Struct('<II')
_I = struct.Struct('<I')


# ---------------------------------------------------------------- pdiff
def pdiff_encode(ranges):
    out = bytearray()
    for s, x in ranges:
        out += _II.pack(s, len(x))
        out += x
    return bytes(out)


def pdiff_iter(blob):
    p = 0
    n = len(blob)
    mv = memoryview(blob)
    while p < n:
        s, ln = _II.unpack_from(blob, p)
        p += 8
        yield s, mv[p:p + ln]
        p += ln


def pdiff_apply(src, blob, expect_len=None):
    out = bytearray(src)
    for s, x in pdiff_iter(blob):
        if s + len(x) > len(out):
            raise ValueError('pdiff range past end')
        out[s:s + len(x)] = x
    if expect_len is not None and len(out) != expect_len:
        raise ValueError('pdiff length')
    return bytes(out)


def pdiff_make(a, b, merge=8):
    """same-length positional diff (pure Python fallback; make_krp uses numpy for speed)."""
    if len(a) != len(b):
        raise ValueError('pdiff needs equal lengths')
    out = []
    i = 0
    n = len(a)
    while i < n:
        if a[i] == b[i]:
            i += 1
            continue
        s = i
        e = i + 1
        j = e
        while j < n:
            if a[j] != b[j]:
                e = j + 1
                j += 1
            elif j - e < merge:
                j += 1
            else:
                break
        out.append((s, bytes(b[s:e])))
        i = e
    return out


# ---------------------------------------------------------------- cdiff
def cdiff_encode(ops):
    out = bytearray()
    for o in ops:
        if o[0] == 'C':
            out += b'C' + _II.pack(o[1], o[2])
        else:
            out += b'L' + _I.pack(len(o[1])) + o[1]
    return bytes(out)


def cdiff_iter(blob):
    p = 0
    n = len(blob)
    mv = memoryview(blob)
    while p < n:
        t = blob[p]
        if t == 0x43:   # 'C'
            s, ln = _II.unpack_from(blob, p + 1)
            p += 9
            yield 'C', s, ln
        elif t == 0x4C:  # 'L'
            ln = _I.unpack_from(blob, p + 1)[0]
            p += 5
            yield 'L', mv[p:p + ln], ln
            p += ln
        else:
            raise ValueError('bad cdiff op')


def cdiff_apply(src, blob):
    out = bytearray()
    mv = memoryview(src)
    for t, a, ln in cdiff_iter(blob):
        if t == 'C':
            if a + ln > len(src):
                raise ValueError('cdiff copy past end')
            out += mv[a:a + ln]
        else:
            out += a
    return bytes(out)


def cdiff_literals(blob):
    return [bytes(a) for t, a, ln in cdiff_iter(blob) if t == 'L']


def pdiff_literals(blob):
    return [bytes(x) for s, x in pdiff_iter(blob)]


K = 8


def _ext(a, i, b, j):
    n = min(len(a) - i, len(b) - j)
    s = 0
    step = 4096
    while s < n:
        e = min(n, s + step)
        if a[i + s:i + e] == b[j + s:j + e]:
            s = e
            step = min(step * 2, 1 << 20)
            continue
        if step > 16:
            step = max(step // 8, 1)
            continue
        while s < e and a[i + s] == b[j + s]:
            s += 1
        return s
    return s


def cdiff_make(a, b, minmatch=16, S=8):
    """greedy copy/literal diff (phase-1 cdiff.py): index a every S bytes; a hit is extended backward into the pending
    literal run and forward."""
    idx = {}
    for p in range(((len(a) - K) // S) * S, -1, -S):
        idx[a[p:p + K]] = p
    ops = []
    lit = bytearray()
    j = 0
    nxt = 0
    n = len(b)

    def flush():
        if lit:
            ops.append(('L', bytes(lit)))
            lit.clear()
    while j < n:
        best = (0, 0, 0)
        if nxt < len(a) and a[nxt] == b[j]:
            ln = _ext(a, nxt, b, j)
            if ln >= minmatch:
                best = (nxt, ln, 0)
        if best[1] == 0 and j < len(a) and a[j] == b[j]:
            ln = _ext(a, j, b, j)
            if ln >= minmatch:
                best = (j, ln, 0)
        if best[1] == 0 and j + K <= n:
            p = idx.get(b[j:j + K])
            if p is not None:
                ln = _ext(a, p, b, j)
                bk = 0
                while bk < len(lit) and p - bk - 1 >= 0 and a[p - bk - 1] == lit[len(lit) - 1 - bk]:
                    bk += 1
                if ln + bk >= minmatch:
                    best = (p, ln, bk)
        if best[1]:
            src, ln, bk = best
            if bk:
                del lit[len(lit) - bk:]
            flush()
            ops.append(('C', src - bk, ln + bk))
            j += ln
            nxt = src + ln
        else:
            lit.append(b[j])
            j += 1
            nxt += 1
    flush()
    return ops
