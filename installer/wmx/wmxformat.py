"""captions.wmx 형식 (설계 5-2) — 읽기/쓰기 공용 정의. 표준 라이브러리만 사용(Python 3.14).

판 2 (WMX2, 2026-12-18): 원본 노출 막기. 결과 바이트가 0인 구간에서는 XOR = 원본이 되므로,
결과가 0인 연속 구간이 MASK_MIN(48)바이트 이상이고 원본에 0 아닌 바이트가 있으면 그 구간의 XOR을 0으로 싣고
행에 '가림' 표시(len 상위 8비트의 FLAG_MASKED)와 메타 masks {행: [[시작, 길이], ...]}를 둔다.
가린 구간의 결과는 0으로 정해져 있어 적용은 그대로 되지만, 원본은 wmx로 다시 만들 수 없다
→ 가린 행은 적용 때 원본 행 전체를 백업 파일(backup_path)에 남기고 되돌리기 때 그것을 쓴다.
판 1(WMX1) 파일도 읽는다(가림 없음).

파일 배치
    0      4  b'WMX1'
    4      4  메타 JSON 길이 (u32 LE)
    8      M  메타 JSON (UTF-8)
    8+M    T  표: 행 56바이트 × rows (CAS·위치 순)
    8+M+T  …  본문: 조각별 zstd 프레임을 순서대로 이어 붙임

행 56바이트 (리틀엔디언)
    cas  u16 | off u48 | len u32(하위 24비트 길이, 상위 8비트 표시) | pre 16 | post 16 | anchor 12
    pre/post = SHA-256(원본/결과 바이트) 앞 16바이트, anchor = 원본 앞 12바이트

본문: 표 순서대로 이어 붙인 XOR(원본 ⊕ 결과) 바이트를, 행 경계에 맞춘 약 4 MiB 조각으로
나눠 조각마다 따로 zstd 압축(체크섬 켬). 메타 'chunks' = [[첫 행, 행 수, 원래 크기,
본문 안 위치, 압축 크기], ...]. 본문 안 위치는 본문 시작 기준.
"""
from __future__ import annotations

import hashlib
import json
import os
import struct
from array import array

MAGIC = b'WMX2'
MAGICS = (b'WMX1', b'WMX2')
FLAG_MASKED = 0x01
MASK_MIN = 48        # 결과 0 구간이 이 길이 이상이면 가림 (배포 규칙: 64바이트 넘는 원본 조각 금지)
ROW_SIZE = 56
ROW = struct.Struct('<H6sI16s16s12s')
assert ROW.size == ROW_SIZE
FP_LEN = 16
ANCHOR_LEN = 12


def fp(data) -> bytes:
    """지문: SHA-256 앞 16바이트."""
    return hashlib.sha256(data).digest()[:FP_LEN]


def pack_row(cas: int, off: int, length: int, pre: bytes, post: bytes, anchor: bytes, flags: int = 0) -> bytes:
    assert length < (1 << 24)
    return ROW.pack(cas, off.to_bytes(6, 'little'), length | (flags << 24), pre, post, anchor)


class WmxFile:
    """captions.wmx 읽기. 표는 메모리에(약 14 MB), 본문은 조각 단위로 필요할 때만 읽는다."""

    def __init__(self, path: str):
        self.path = path
        with open(path, 'rb') as f:
            head = f.read(8)
            if head[:4] not in MAGICS:
                raise ValueError('WMX 파일이 아닙니다: %s' % path)
            self.magic = head[:4]
            mlen = struct.unpack('<I', head[4:8])[0]
            self.meta = json.loads(f.read(mlen).decode('utf-8'))
            self.rows = int(self.meta['rows'])
            tsize = self.rows * ROW_SIZE
            self.table = f.read(tsize)
            if len(self.table) != tsize:
                raise ValueError('표가 잘렸습니다')
        self.body_off = 8 + mlen + tsize
        self.cas = list(self.meta['cas'])
        self.chunks = [tuple(c) for c in self.meta['chunks']]
        self.table_sha = self.meta.get('table_sha256')
        n = self.rows
        cas_a = array('H', bytes(2 * n))
        off_a = array('q', bytes(8 * n))
        len_a = array('I', bytes(4 * n))
        self.flags = bytearray(n)
        t = self.table
        unpack = struct.unpack_from
        for i in range(n):
            c, o6, ln = unpack('<H6sI', t, i * ROW_SIZE)
            cas_a[i] = c
            off_a[i] = int.from_bytes(o6, 'little')
            len_a[i] = ln & 0xFFFFFF
            if ln >> 24:
                self.flags[i] = ln >> 24
        self.masks = {int(k): [tuple(r) for r in v] for k, v in self.meta.get('masks', {}).items()}
        for i in self.masks:
            if not self.flags[i] & FLAG_MASKED:
                raise ValueError('가림 표시 불일치 행 %d' % i)
        if sum(1 for f in self.flags if f & FLAG_MASKED) != len(self.masks):
            raise ValueError('가림 표시 수 불일치')
        self.cas_idx = cas_a
        self.off = off_a
        self.len = len_a
        # 행 → 조각 번호, 조각 안 시작 위치
        self.row_chunk = array('I', bytes(4 * n))
        self.row_xoff = array('I', bytes(4 * n))
        for ci, (r0, rn, raw, boff, bsize) in enumerate(self.chunks):
            p = 0
            for r in range(r0, r0 + rn):
                self.row_chunk[r] = ci
                self.row_xoff[r] = p
                p += len_a[r]
            if p != raw:
                raise ValueError('조각 %d 크기 불일치' % ci)
        # CAS별 행 범위 (표가 CAS 순이므로 연속)
        self.cas_rows: dict[int, tuple[int, int]] = {}
        i = 0
        while i < n:
            c = cas_a[i]
            j = i
            while j < n and cas_a[j] == c:
                j += 1
            if c in self.cas_rows:
                raise ValueError('표가 CAS 순이 아닙니다')
            self.cas_rows[c] = (i, j)
            i = j

    def pre(self, i: int) -> bytes:
        b = i * ROW_SIZE + 12
        return self.table[b:b + 16]

    def post(self, i: int) -> bytes:
        b = i * ROW_SIZE + 28
        return self.table[b:b + 16]

    def anchor(self, i: int) -> bytes:
        b = i * ROW_SIZE + 44
        return self.table[b:b + 12]

    def read_chunk_raw(self, ci: int, fh=None) -> bytes:
        """조각 ci의 XOR 바이트(압축 풀린 것)."""
        from compression import zstd
        r0, rn, raw, boff, bsize = self.chunks[ci]
        own = fh is None
        if own:
            fh = open(self.path, 'rb')
        try:
            fh.seek(self.body_off + boff)
            comp = fh.read(bsize)
        finally:
            if own:
                fh.close()
        data = zstd.decompress(comp)
        if len(data) != raw:
            raise ValueError('조각 %d 풀린 크기 불일치' % ci)
        return data

    def row_xor(self, raw_chunk: bytes, i: int) -> bytes:
        p = self.row_xoff[i]
        return raw_chunk[p:p + self.len[i]]

    def is_masked(self, i: int) -> bool:
        return bool(self.flags[i] & FLAG_MASKED)

    def make_new(self, orig, x, i: int) -> bytes:
        """원본 + XOR → 결과. 가린 구간은 0."""
        new = xor_bytes(orig, x)
        m = self.masks.get(i)
        if m:
            b = bytearray(new)
            for s, l in m:
                b[s:s + l] = bytes(l)
            new = bytes(b)
        return new

    def post_anchor(self, x, i: int) -> bytes:
        """결과 앞 12바이트(= 표지 ⊕ XOR[:12], 가린 곳은 0)."""
        a = bytearray(xor_bytes(self.anchor(i), x[:12]))
        for s, l in self.masks.get(i, ()):
            for k in range(s, min(12, s + l)):
                a[k] = 0
        return bytes(a)


def xor_bytes(a: bytes, b: bytes) -> bytes:
    n = len(a)
    return (int.from_bytes(a, 'little') ^ int.from_bytes(b, 'little')).to_bytes(n, 'little')


def file_sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        while True:
            b = f.read(8 << 20)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def cas_abs(game_dir: str, rel: str) -> str:
    return os.path.join(game_dir, *rel.split('/'))
