"""Frostbite cas block streams: 8-byte big-endian header (ulen u32, code u16, csize low u16; csize bits 16..19 in code low
nibble). 0x0070 = stored, 0x1170/0x1570/0x1970 = Oodle Kraken.

Recipe (one item per NEW block, recorded by make_krp from the applied build):
  ['C', i]                 copy ORIGINAL block i verbatim (header + payload, read from the target's own file)
  ['R', ulen]              stored block of the next ulen payload bytes
  ['K', ulen, params, ..]  Kraken block of the next ulen payload bytes, params = [kind, level, sst, mml]
followed by `tail` zero bytes (region padding)."""
import struct

STORED = 0x0070
KRAKEN = 0x1170


def parse(stream):
    """-> (blocks [(pos, ulen, code, csize)], end_pos); stops at an all-zero header or a block that does not fit."""
    p = 0
    out = []
    n = len(stream)
    while p + 8 <= n:
        ul, code, sl = struct.unpack_from('>IHH', stream, p)
        fs = sl | ((code & 0xF) << 16)
        if ul == 0 and code == 0:
            break
        if p + 8 + fs > n:
            break
        out.append((p, ul, code, fs))
        p += 8 + fs
    return out, p


def decode(stream, blocks, oodle):
    out = bytearray()
    mv = memoryview(stream)
    for p, ul, code, fs in blocks:
        c = code & 0xFFF0
        if c == STORED:
            out += mv[p + 8:p + 8 + fs]
        elif c in (0x1170, 0x1570, 0x1970):
            out += oodle.decompress(bytes(mv[p + 8:p + 8 + fs]), ul)
        else:
            raise ValueError('unknown block code %#x' % code)
    return bytes(out)


def hdr(ul, code, n):
    return struct.pack('>IHH', ul, code | ((n >> 16) & 0xF), n & 0xFFFF)


def encode(orig_stream, orig_blocks, payload, recipe, tail, oodle):
    """Re-create the new block stream from the original stream (for 'C'), the new payload and the recipe."""
    out = bytearray()
    u = 0
    mv = memoryview(payload)
    for it in recipe:
        t = it[0]
        if t == 'C':
            p, ul, code, fs = orig_blocks[it[1]]
            out += orig_stream[p:p + 8 + fs]
            u += ul
        elif t == 'R':
            ul = it[1]
            out += hdr(ul, STORED, ul)
            out += mv[u:u + ul]
            u += ul
        elif t == 'K':
            ul = it[1]
            c = oodle.compress(bytes(mv[u:u + ul]), it[2])
            out += hdr(ul, KRAKEN, len(c))
            out += c
            u += ul
        else:
            raise ValueError('bad recipe item %r' % (it,))
    if u != len(payload):
        raise ValueError('recipe covers %d of %d payload bytes' % (u, len(payload)))
    out += b'\0' * tail
    return bytes(out)
