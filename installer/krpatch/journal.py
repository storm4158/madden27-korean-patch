"""Write journal (undo log) shared by the text writer (krpatch) and the caption-marker engine (wmx.wmxengine).

Contract (WORK_RULES "journal"):
    j = Journal(state_dir)
    j.begin(tag)                                   start one transaction (a bundle or a batch of a few MB)
    j.record(cas_abs_path, off, before_bytes)      store the CURRENT bytes of a region BEFORE overwriting it
    j.sync() / j.flush()                           (recommended) fsync the journal: call once after the records of a
                                                   batch and before writing the game file -> also safe against power
                                                   loss. Without it record() is safe against a killed process (data is
                                                   in the OS cache) but not against power loss. W2 calls flush().
    j.commit()                                     fsync every game file touched in this transaction, then empty the
                                                   journal. A record() after commit() starts the next transaction with
                                                   the same tag (W2 calls begin() once and commit() per batch).
    j.finish()                                     end of a writer's run: an open transaction without records is
                                                   dropped, one with records is committed
    j.recover(game_dir) -> dict | None             put back every recorded region of an unfinished transaction
                                                   (newest first), fsync, empty the journal. Called when the installer starts.

File <state_dir>/journal.bin:
    b'KRJ2' u32 n  header JSON {tag, started, pid, game_dir}
    records: b'R' u32 n  JSON {p: abs path, r: path relative to game_dir or null, o: offset, n: length, h: sha256(before)}  before-bytes
A torn last record (crash while journaling) is ignored: its region was not written yet (record() returns before the write).
Recovery restores only intact records; it never touches a region that was not recorded."""
import hashlib
import json
import os
import struct
import time

MAGIC = b'KRJ2'


class JournalError(Exception):
    pass


def _fsync_path(path):
    """flush a file's cached writes to disk (FlushFileBuffers on Windows flushes the file, not only one handle)."""
    with open(path, 'r+b') as f:
        os.fsync(f.fileno())


class Journal:
    def __init__(self, state_dir, game_dir=None):
        self.dir = state_dir
        self.path = os.path.join(state_dir, 'journal.bin')
        self.game_dir = game_dir
        self._f = None
        self._touched = {}
        self.tag = None
        self._last_tag = None
        self._txn_records = 0
        self.records = 0
        self.bytes = 0
        self.transactions = 0

    # ------------------------------------------------------------ inspection
    def pending(self):
        """-> {'tag', 'started', 'records'} of an unfinished transaction left on disk, or None."""
        if self._f is not None or not os.path.exists(self.path):
            return None
        try:
            hdr, recs, torn = self._read()
        except JournalError:
            return {'tag': '?', 'started': '?', 'records': 0, 'damaged': True}
        return {'tag': hdr.get('tag'), 'started': hdr.get('started'), 'records': len(recs), 'torn': torn}

    @property
    def active(self):
        return self._f is not None

    # ------------------------------------------------------------ writing side
    def begin(self, tag):
        if self._f is not None:
            if self._txn_records == 0:              # nothing recorded yet: just rename the transaction
                self.tag = self._last_tag = str(tag)
                return
            raise JournalError('journal: transaction %r still open' % self.tag)
        if os.path.exists(self.path) and os.path.getsize(self.path) > 0:
            raise JournalError('journal: an unfinished transaction is on disk - call recover() first')
        os.makedirs(self.dir, exist_ok=True)
        hdr = json.dumps(dict(tag=str(tag), started=time.strftime('%Y-%m-%d %H:%M:%S'), pid=os.getpid(),
                              game_dir=self.game_dir), ensure_ascii=False).encode('utf-8')
        f = open(self.path, 'wb')
        f.write(MAGIC + struct.pack('<I', len(hdr)) + hdr)
        f.flush()
        os.fsync(f.fileno())
        self._f = f
        self._touched = {}
        self._txn_records = 0
        self.tag = self._last_tag = str(tag)

    def record(self, cas_abs_path, off, before_bytes):
        if self._f is None:
            if self._last_tag is None:
                raise JournalError('journal: record() before begin()')
            self.begin(self._last_tag)              # next batch of the same writer
        ap = os.path.abspath(cas_abs_path)
        rel = None
        if self.game_dir:
            try:
                r = os.path.relpath(ap, self.game_dir)
                if not r.startswith('..') and not os.path.isabs(r):
                    rel = r.replace('\\', '/')
            except ValueError:
                pass
        b = bytes(before_bytes)
        meta = json.dumps(dict(p=ap, r=rel, o=int(off), n=len(b), h=hashlib.sha256(b).hexdigest()),
                          ensure_ascii=False).encode('utf-8')
        self._f.write(b'R' + struct.pack('<I', len(meta)) + meta + b)
        self._f.flush()                               # reaches the OS before the caller writes the game file
        self._touched[os.path.normcase(ap)] = ap
        self._txn_records += 1
        self.records += 1
        self.bytes += len(b)

    def sync(self):
        if self._f is not None:
            self._f.flush()
            os.fsync(self._f.fileno())

    flush = sync

    def finish(self):
        """end of a writer's run (normal return)."""
        if self._f is None:
            self._last_tag = None
            return
        if self._txn_records:
            self.commit()
        else:
            self._f.close()
            self._f = None
            self._clear()
            self.tag = None
        self._last_tag = None

    def commit(self):
        if self._f is None:
            return
        for p in self._touched.values():
            if os.path.exists(p):
                _fsync_path(p)
        self._f.close()
        self._f = None
        self._clear()
        self._touched = {}
        self._txn_records = 0
        self.transactions += 1
        self.tag = None

    def abort_close(self):
        """close the handle without clearing (the transaction stays on disk for recover())."""
        self._last_tag = None
        if self._f is not None:
            try:
                self._f.close()
            finally:
                self._f = None

    def _clear(self):
        try:
            os.remove(self.path)
        except FileNotFoundError:
            pass

    # ------------------------------------------------------------ recovery
    def _read(self):
        with open(self.path, 'rb') as f:
            data = f.read()
        if len(data) < 8 or data[:4] != MAGIC:
            if len(data) == 0:
                return {}, [], False
            raise JournalError('journal header damaged')
        n = struct.unpack_from('<I', data, 4)[0]
        if 8 + n > len(data):
            return {'tag': '?'}, [], True                     # torn header: nothing was written after it
        try:
            hdr = json.loads(data[8:8 + n].decode('utf-8'))
        except ValueError:
            return {'tag': '?'}, [], True
        pos = 8 + n
        recs = []
        torn = False
        while pos < len(data):
            if data[pos:pos + 1] != b'R' or pos + 5 > len(data):
                torn = True
                break
            m = struct.unpack_from('<I', data, pos + 1)[0]
            if pos + 5 + m > len(data):
                torn = True
                break
            try:
                meta = json.loads(data[pos + 5:pos + 5 + m].decode('utf-8'))
            except ValueError:
                torn = True
                break
            s = pos + 5 + m
            e = s + meta['n']
            if e > len(data):
                torn = True
                break
            b = data[s:e]
            if hashlib.sha256(b).hexdigest() != meta['h']:
                torn = True
                break
            recs.append((meta, b))
            pos = e
        return hdr, recs, torn

    def recover(self, game_dir=None):
        """-> None (nothing to do) or {'tag', 'restored', 'torn', 'started'}. Raises JournalError when a file is missing
        (the journal is kept so that a later run can finish the recovery)."""
        if self._f is not None:
            raise JournalError('journal: recover() while a transaction is open')
        if not os.path.exists(self.path):
            return None
        hdr, recs, torn = self._read()
        gd = game_dir or self.game_dir or hdr.get('game_dir')
        targets = []
        for meta, b in recs:
            p = meta['p']
            if meta.get('r') and gd:
                p = os.path.join(gd, *meta['r'].split('/'))
            targets.append((p, meta['o'], b))
        missing = sorted({p for p, _, _ in targets if not os.path.exists(p)})
        if missing:
            raise JournalError('복구할 게임 파일이 없습니다: %s' % missing[0])
        files = {}
        try:
            for p, off, b in reversed(targets):
                key = os.path.normcase(p)
                if key not in files:
                    files[key] = open(p, 'r+b')
                f = files[key]
                f.seek(off)
                f.write(b)
            for f in files.values():
                f.flush()
                os.fsync(f.fileno())
        finally:
            for f in files.values():
                f.close()
        self._clear()
        return dict(tag=hdr.get('tag'), started=hdr.get('started'), restored=len(targets), torn=torn)
