"""KRP1 / KRP2 patch container (reader accepts both; writer writes either).

  magic  b'KRP1\\r\\n\\x1a\\n' or b'KRP2\\r\\n\\x1a\\n'  (8)
  u32    header length, header JSON (utf-8):
         KRP1 {"format": 1, "manifest": [off, clen, rawlen, sha256(raw)], "segments": [[name, off, clen, rawlen, sha256(raw)], ...]}
         KRP2 {"format": "KRP2", "target_build": "27207998", "game_version": "1.0.141.59947", "manifest": [...], "segments": [...]}
  blobs  (offsets are absolute file offsets): manifest.json xz, data segments xz (one per plan)

A write record points into a segment with "d": [segment_index, offset, length] (uncompressed offsets).
KRP2 write records add: anchor (hex of the first 12 original bytes), bundle (name or null), requires (list of bundle
names), alias_of (id of the write whose built bytes are written here too, or null; such records carry m = "alias" and
no recipe/d). The .krp generator is a development tool that needs an original game copy; it is not part of this repository."""
import hashlib
import json
import lzma
import os
import struct

MAGIC = b'KRP1\r\n\x1a\n'
MAGIC2 = b'KRP2\r\n\x1a\n'
MAGICS = {MAGIC: 1, MAGIC2: 'KRP2'}
XZ_PRESET = 9 | lzma.PRESET_EXTREME


class KrpError(Exception):
    pass


def write_krp(path, manifest, segments, preset=XZ_PRESET, workers=1, fmt=1, header_extra=None):
    """segments = [(name, raw bytes)]; fmt = 1 (KRP1) or 'KRP2' (header_extra: target_build, game_version)"""
    if fmt not in (1, 'KRP2'):
        raise KrpError('unknown KRP format %r' % (fmt,))
    magic = MAGIC if fmt == 1 else MAGIC2
    extra = dict(header_extra or {}) if fmt == 'KRP2' else {}
    raw_m = json.dumps(manifest, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
    items = [('manifest', raw_m)] + list(segments)

    def comp(it):
        return lzma.compress(it[1], preset=preset)
    if workers > 1:
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(workers) as ex:
            comps = list(ex.map(comp, items))
    else:
        comps = [comp(it) for it in items]
    new_hdr = lambda: dict({'format': fmt}, **extra, manifest=None, segments=[])
    hdr = new_hdr()
    # two passes: header length depends on offsets
    for _ in range(3):
        hb = json.dumps(hdr, separators=(',', ':')).encode()
        pos = len(magic) + 4 + len(hb) + 64      # 64 bytes slack, header is padded with spaces
        hdr = new_hdr()
        for (name, raw), c in zip(items, comps):
            ent = [pos, len(c), len(raw), hashlib.sha256(raw).hexdigest()]
            if name == 'manifest':
                hdr['manifest'] = ent
            else:
                hdr['segments'].append([name] + ent)
            pos += len(c)
    hb = json.dumps(hdr, separators=(',', ':')).encode()
    first = hdr['manifest'][0]
    pad = first - (len(magic) + 4 + len(hb))
    if pad < 0:
        raise KrpError('header slack')
    hb += b' ' * pad
    tmp = path + '.tmp'
    with open(tmp, 'wb') as f:
        f.write(magic + struct.pack('<I', len(hb)) + hb)
        for c in comps:
            f.write(c)
    os.replace(tmp, path)
    return os.path.getsize(path)


class Krp:
    def __init__(self, path):
        self.path = path
        with open(path, 'rb') as f:
            magic = f.read(8)
            if magic not in MAGICS:
                raise KrpError('KRP 형식이 아닙니다: %s' % path)
            n = struct.unpack('<I', f.read(4))[0]
            if n > 1 << 24:
                raise KrpError('KRP 헤더가 손상되었습니다')
            self.header = json.loads(f.read(n).decode('utf-8'))
        if self.header.get('format') != MAGICS[magic]:
            raise KrpError('지원하지 않는 KRP 판입니다')
        self.format = 'KRP1' if MAGICS[magic] == 1 else 'KRP2'
        self.is_krp2 = self.format == 'KRP2'
        self.size = os.path.getsize(path)
        self._manifest = None

    def _blob(self, ent):
        off, clen, rawlen, sha = ent
        if off + clen > self.size:
            raise KrpError('KRP 파일이 잘렸습니다(다운로드가 덜 되었을 수 있음)')
        with open(self.path, 'rb') as f:
            f.seek(off)
            c = f.read(clen)
        raw = lzma.decompress(c)
        if len(raw) != rawlen or hashlib.sha256(raw).hexdigest() != sha:
            raise KrpError('KRP 데이터 해시가 맞지 않습니다(파일 손상)')
        return raw

    @property
    def manifest(self):
        if self._manifest is None:
            self._manifest = json.loads(self._blob(self.header['manifest']).decode('utf-8'))
        return self._manifest

    @property
    def target_build(self):
        """KRP2: header target_build; KRP1: manifest buildid"""
        return self.header.get('target_build') or (str(self.manifest.get('buildid')) if self.manifest.get('buildid') else None)

    @property
    def game_version(self):
        """KRP2 only (KRP1 -> None)"""
        return self.header.get('game_version') or self.manifest.get('game_version')

    @property
    def writes(self):
        """write records; KRP1 records get the KRP2 fields with neutral values (anchor None, bundle None, requires [],
        alias_of None) so callers can treat both formats alike"""
        ws = self.manifest['writes']
        if not self.is_krp2:
            for w in ws:
                w.setdefault('anchor', None)
                w.setdefault('bundle', None)
                w.setdefault('requires', [])
                w.setdefault('alias_of', None)
        return ws

    @property
    def segments(self):
        return self.header['segments']

    def segment_bytes(self, i):
        return self._blob(self.header['segments'][i][1:])

    def extract_segment(self, i, out_path):
        """streaming decompression to a file (bounded memory); verifies sha."""
        name, off, clen, rawlen, sha = self.header['segments'][i]
        h = hashlib.sha256()
        d = lzma.LZMADecompressor()
        n = 0
        tmp = out_path + '.part'
        with open(self.path, 'rb') as f, open(tmp, 'wb') as o:
            f.seek(off)
            left = clen
            while left:
                c = f.read(min(left, 1 << 20))
                if not c:
                    raise KrpError('KRP 파일이 잘렸습니다')
                left -= len(c)
                out = d.decompress(c, max_length=8 << 20)        # bounded output: zero-heavy data expands a lot
                while True:
                    h.update(out)
                    n += len(out)
                    o.write(out)
                    if d.needs_input or d.eof:
                        break
                    out = d.decompress(b'', max_length=8 << 20)
        if n != rawlen or h.hexdigest() != sha:
            os.remove(tmp)
            raise KrpError('KRP 데이터 해시가 맞지 않습니다(파일 손상): %s' % name)
        os.replace(tmp, out_path)
        return out_path
