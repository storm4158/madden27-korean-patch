"""Original-bytes backup for text writes, content-addressed by the sha256 of the original (pre) bytes.

<backup_dir>  (default %LOCALAPPDATA%\\MaddenKR\\backup)
  backup_index.json   {"format": 2, "blobs": {"<sha256>": ["data_000.bin", offset, length]}, "meta": {...}}
  data_000.bin ...    concatenated originals (one new file per install run; fsync'd before the index is replaced)

Content addressing: a relocated write, a duplicate target and an alias copy all share one blob, and a re-install never
stores the same original twice. Caption markers are not backed up (XOR again = original)."""
import hashlib
import json
import os

sha256 = lambda b: hashlib.sha256(b).hexdigest()


def _atomic_json(path, obj, indent=None):
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(obj, f, ensure_ascii=False, indent=indent, separators=(',', ':') if indent is None else None)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


class BackupError(Exception):
    pass


class BlobStore:
    def __init__(self, path):
        self.dir = path
        self.index_path = os.path.join(path, 'backup_index.json')
        self._idx = None

    @property
    def index(self):
        if self._idx is None:
            idx = None
            if os.path.exists(self.index_path):
                with open(self.index_path, encoding='utf-8') as f:
                    idx = json.load(f)
                if idx.get('format') != 2:
                    raise BackupError('backup index format %r is not supported' % idx.get('format'))
            self._idx = idx or {'format': 2, 'blobs': {}, 'meta': {}}
        return self._idx

    def exists(self):
        return os.path.exists(self.index_path) and bool(self.index['blobs'])

    def has(self, sha):
        e = self.index['blobs'].get(sha)
        return bool(e) and os.path.exists(os.path.join(self.dir, e[0]))

    def count(self):
        return len(self.index['blobs'])

    def total_bytes(self):
        return sum(e[2] for e in self.index['blobs'].values())

    def read(self, sha):
        e = self.index['blobs'].get(sha)
        if not e:
            raise BackupError('백업에 원본(%s…)이 없습니다' % sha[:12])
        with open(os.path.join(self.dir, e[0]), 'rb') as f:
            f.seek(e[1])
            b = f.read(e[2])
        if len(b) != e[2] or sha256(b) != sha:
            raise BackupError('백업 원본(%s…)이 손상되었습니다' % sha[:12])
        return b

    def add(self, items, meta=None, progress=None):
        """items: iterable of (sha, bytes); already stored shas are skipped. -> bytes added"""
        os.makedirs(self.dir, exist_ok=True)
        n = 0
        while os.path.exists(os.path.join(self.dir, 'data_%03d.bin' % n)):
            n += 1
        name = 'data_%03d.bin' % n
        path = os.path.join(self.dir, name)
        new = {}
        pos = 0
        with open(path, 'wb') as f:
            for i, (sha, b) in enumerate(items):
                if sha in new or self.has(sha):
                    continue
                if sha256(b) != sha:
                    raise BackupError('백업할 원본의 해시가 맞지 않습니다(%s…)' % sha[:12])
                f.write(b)
                new[sha] = [name, pos, len(b)]
                pos += len(b)
                if progress:
                    progress(len(new))
            f.flush()
            os.fsync(f.fileno())
        if not new:
            os.remove(path)
            return 0
        idx = self.index
        idx['blobs'].update(new)
        if meta:
            idx.setdefault('meta', {}).update(meta)
        _atomic_json(self.index_path, idx)
        return pos

    def verify(self, shas):
        """-> [bad sha] (reads every byte)"""
        bad = []
        for s in shas:
            try:
                self.read(s)
            except (BackupError, OSError):
                bad.append(s)
        return bad

    def remove(self):
        """delete the whole store (after a complete uninstall)."""
        if not os.path.isdir(self.dir):
            return
        for fn in os.listdir(self.dir):
            if (fn.startswith('data_') and fn.endswith('.bin')) or fn in ('backup_index.json', 'backup_index.json.tmp'):
                os.remove(os.path.join(self.dir, fn))
        self._idx = None
