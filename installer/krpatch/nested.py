"""Nested containers rebuilt at install time (our own text goes in, the compressed layers are recomputed):
  BGFA1.05 (.ast/.ibx archives inside R15 legacy chunk streams): entries re-deflated with zopfli(numiterations=15)
  FrTk .ftc (one zlib stream): 78 9C + k empty stored blocks + stored(F[:r]) + zopfli(F[r:], numiterations=1) + adler32"""
import struct
import zlib

EMPTY_STORED = b'\x00\x00\x00\xff\xff'


def zopfli_zlib(raw, iterations):
    import zopfli.zlib as zz
    return zz.compress(raw, numiterations=iterations)


# ---------------------------------------------------------------- BGFA
def bgfa_parse(d):
    if bytes(d[:8]) != b'BGFA1.05':
        raise ValueError('not BGFA1.05')
    n1, n, ioff, isz = struct.unpack_from('<IIQQ', d, 8)
    w = bytes(d[0x20:0x28])
    ntypes = struct.unpack_from('<I', d, 0x28)[0]
    p = ioff + 4 * ntypes
    ents = []
    for i in range(n):
        e = {'pos': p}
        e['flag'] = d[p]
        p += 1
        e['index'] = int.from_bytes(d[p:p + w[1]], 'little')
        p += w[1]
        e['kind'] = struct.unpack_from('<h', d, p)[0]
        p += 2
        e['hash'] = bytes(d[p:p + w[2] - 2])
        p += w[2] - 2
        e['off_pos'] = p
        e['off'] = int.from_bytes(d[p:p + w[3]], 'little') * 8
        p += w[3]
        e['comp_pos'] = p
        e['comp'] = int.from_bytes(d[p:p + w[4]], 'little')
        p += w[4]
        e['delta_pos'] = p
        e['delta'] = int.from_bytes(d[p:p + w[5]], 'little')
        p += w[5]
        ents.append(e)
    if p != ioff + isz:
        raise ValueError('BGFA index size mismatch')
    return {'n': n, 'widths': w, 'ioff': ioff, 'isz': isz, 'ntypes': ntypes, 'entries': ents, 'index_end': p}


def bgfa_len(info):
    return max([info['index_end']] + [e['off'] + e['comp'] for e in info['entries']])


def bgfa_entry_comp(d0, e):
    return bytes(d0[e['off']:e['off'] + e['comp']])


def bgfa_entry_raw(d0, e):
    c = bgfa_entry_comp(d0, e)
    return zlib.decompress(c) if e['flag'] & 1 else c


def bgfa_rebuild(d0, info0, new_payloads):
    """bgfa_lib.bgfa_rebuild(keep_size=False) with precomputed payloads {k: (payload, rawlen)}."""
    out = bytearray(d0[:info0['index_end']])
    w = info0['widths']
    pos = (info0['index_end'] + 7) // 8 * 8
    for k, e in sorted(enumerate(info0['entries']), key=lambda ke: ke[1]['off']):
        if k in new_payloads:
            payload, rawlen = new_payloads[k]
        else:
            payload = d0[e['off']:e['off'] + e['comp']]
            rawlen = e['comp'] + e['delta']
        pos = (pos + 7) // 8 * 8
        if len(out) < pos:
            out += b'\0' * (pos - len(out))
        out += payload
        out[e['off_pos']:e['off_pos'] + w[3]] = (pos // 8).to_bytes(w[3], 'little')
        out[e['comp_pos']:e['comp_pos'] + w[4]] = len(payload).to_bytes(w[4], 'little')
        out[e['delta_pos']:e['delta_pos'] + w[5]] = (rawlen - len(payload)).to_bytes(w[5], 'little')
        pos += len(payload)
    return bytes(out)


# ---------------------------------------------------------------- FrTk .ftc
def stored(data):
    out = bytearray()
    for i in range(0, len(data), 65535):
        c = data[i:i + 65535]
        out += b'\x00' + struct.pack('<HH', len(c), len(c) ^ 0xFFFF) + c
    return bytes(out)


def ftc_split(P):
    """P = zlib stream + trailing bytes -> (F decoded, consumed length)"""
    o = zlib.decompressobj()
    F = o.decompress(P) + o.flush()
    return F, len(P) - len(o.unused_data)


def ftc_build(F1, k, r):
    z = zopfli_zlib(F1[r:], 1)[2:-4]
    return b'\x78\x9c' + EMPTY_STORED * k + stored(F1[:r]) + z + struct.pack('>I', zlib.adler32(F1))


def ftc_kr(P1):
    """recover (k, r) of a deflate_exact stream"""
    p = 2
    k = 0
    r = 0
    while P1[p:p + 5] == EMPTY_STORED:
        k += 1
        p += 5
    while P1[p] & 0x07 == 0:
        n = struct.unpack_from('<H', P1, p + 1)[0]
        if n == 0 or struct.unpack_from('<H', P1, p + 3)[0] != n ^ 0xFFFF:
            break
        r += n
        p += 5 + n
    return k, r
