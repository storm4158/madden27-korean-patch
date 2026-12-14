"""Original-region backup store and the write journal.

backup_dir/
  backup_index.json   {"format":1, "appid", "buildid", "patch", "regions": {"<id>": [file, foff, len, sha256]}}
  data_000.bin ...    concatenated original regions (append-only per session, fsync'd before the index is replaced)
  journal.json        present only while game files are being changed: {"op", "ids", "work", "patch", "started", "pid"}
  journal.log         progress lines (informational)
  installed.json      info about the last completed install"""
import hashlib
import json
import os
import time

sha256 = lambda b: hashlib.sha256(b).hexdigest()


def _atomic_json(path, obj):
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(obj, f, ensure_ascii=False, indent=0)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


class BackupError(Exception):
    pass


class BackupStore:
    def __init__(self, path):
        self.dir = path
        self.index_path = os.path.join(path, 'backup_index.json')
        self._idx = None

    @property
    def index(self):
        if self._idx is None:
            if os.path.exists(self.index_path):
                with open(self.index_path, encoding='utf-8') as f:
                    self._idx = json.load(f)
            else:
                self._idx = {'format': 1, 'regions': {}}
        return self._idx

    def exists(self):
        return os.path.exists(self.index_path)

    def has(self, wid, sha):
        e = self.index['regions'].get(str(wid))
        return bool(e) and e[3] == sha and os.path.exists(os.path.join(self.dir, e[0]))

    def read(self, wid, sha=None):
        e = self.index['regions'].get(str(wid))
        if not e:
            raise BackupError('백업에 구역 %d 이(가) 없습니다' % wid)
        with open(os.path.join(self.dir, e[0]), 'rb') as f:
            f.seek(e[1])
            b = f.read(e[2])
        if len(b) != e[2] or sha256(b) != e[3] or (sha and sha != e[3]):
            raise BackupError('백업 구역 %d 이(가) 손상되었습니다' % wid)
        return b

    def add(self, items, meta, progress=None):
        """items: iterable of (wid, bytes, sha) -> one new data file; index updated atomically after fsync."""
        os.makedirs(self.dir, exist_ok=True)
        n = 0
        while os.path.exists(os.path.join(self.dir, 'data_%03d.bin' % n)):
            n += 1
        name = 'data_%03d.bin' % n
        path = os.path.join(self.dir, name)
        new = {}
        pos = 0
        with open(path, 'wb') as f:
            for i, (wid, b, sha) in enumerate(items):
                if sha256(b) != sha:
                    raise BackupError('백업할 원본 구역 %d 해시 불일치' % wid)
                f.write(b)
                new[str(wid)] = [name, pos, len(b), sha]
                pos += len(b)
                if progress:
                    progress(i + 1)
            f.flush()
            os.fsync(f.fileno())
        if not new:
            os.remove(path)
            return 0
        idx = self.index
        idx.update({k: v for k, v in meta.items()})
        idx['regions'].update(new)
        _atomic_json(self.index_path, idx)
        return pos

    def verify(self, ids_sha):
        """[(wid, sha)] -> list of bad wids (reads every byte)"""
        bad = []
        for wid, sha in ids_sha:
            try:
                self.read(wid, sha)
            except (BackupError, OSError):
                bad.append(wid)
        return bad

    def remove(self):
        if not os.path.isdir(self.dir):
            return
        for fn in os.listdir(self.dir):
            if fn.startswith('data_') and fn.endswith('.bin') or fn in ('backup_index.json', 'installed.json'):
                os.remove(os.path.join(self.dir, fn))
        self._idx = None


class Journal:
    def __init__(self, backup_dir):
        self.dir = backup_dir
        self.path = os.path.join(backup_dir, 'journal.json')
        self.log_path = os.path.join(backup_dir, 'journal.log')
        self._log = None

    def load(self):
        if not os.path.exists(self.path):
            return None
        with open(self.path, encoding='utf-8') as f:
            return json.load(f)

    def begin(self, op, ids, **extra):
        os.makedirs(self.dir, exist_ok=True)
        d = dict(op=op, ids=list(ids), started=time.strftime('%Y-%m-%d %H:%M:%S'), pid=os.getpid())
        d.update(extra)
        _atomic_json(self.path, d)
        self._log = open(self.log_path, 'a', encoding='utf-8')
        self._log.write('%s begin %s %d\n' % (d['started'], op, len(d['ids'])))
        return d

    def reopen(self, why):
        self._log = open(self.log_path, 'a', encoding='utf-8')
        self._log.write('%s %s\n' % (time.strftime('%Y-%m-%d %H:%M:%S'), why))

    def note(self, text):
        if self._log:
            self._log.write(text + '\n')

    def flush(self):
        if self._log:
            self._log.flush()

    def end(self, status='done'):
        if self._log:
            self._log.write('%s end %s\n' % (time.strftime('%Y-%m-%d %H:%M:%S'), status))
            self._log.close()
            self._log = None
        if os.path.exists(self.path):
            os.remove(self.path)
