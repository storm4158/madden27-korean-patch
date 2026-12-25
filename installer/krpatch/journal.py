"""Write journal (undo log) shared by the text writer (krpatch) and the caption-marker engine (wmx.wmxengine).

Contract (WORK_RULES "journal"):
    j = Journal(state_dir)
    j.begin(tag)                                   start one transaction (a bundle or a batch of a few MB)
    j.record(cas_abs_path, off, before, after=None, redo=False)
                                                   store the CURRENT bytes of a region BEFORE overwriting it, plus the
                                                   bytes that are about to be written. redo=True: the transaction puts
                                                   originals back, so recovery finishes it instead of undoing it.
    j.sync() / j.flush()                           fsync the journal: call once after the records of a batch and before
                                                   writing the game file (needed for power loss)
    j.commit()                                     fsync every game file touched in this transaction, then empty the
                                                   journal. A record() after commit() starts the next transaction with
                                                   the same tag (the caption engine calls begin() once, commit() per batch).
    j.finish()                                     end of a writer's run: an open transaction without records is
                                                   dropped, one with records is committed
    j.recover(game_dir, explain) -> dict | None    bring every recorded region of an unfinished transaction to one
                                                   side (before, or after when redo) and empty the journal.

Recovery never trusts the position alone: the store may have updated or repaired the game after the interruption.
A region is written only when its present bytes are the "before" bytes, the "after" bytes or a mixture of the two
(torn write). Anything else belongs to somebody else: it is left alone, counted as 'skipped', and the journal is moved
aside (journal_skipped_*.bin) so that it can never block a later install or uninstall.

File <state_dir>/journal.bin:
    b'KRJ3' u32 n  header JSON {tag, started, pid, game_dir, game_version, buildid}
    records: b'R' u32 n  JSON {p: abs path, r: path relative to game_dir or null, o: offset, n: length, z: file size,
             h: sha256(before + after), a: true when the after bytes follow, g: 'after' for redo}  before [after]
    b'KRJ2' (0.2.0 / 0.2.1): the same without z, a, g and without the after bytes. For those the caller's explain()
    names the other side; what stays unknown is written only when the game is provably the same build (same_build).
A torn last record (crash while journaling) is ignored: its region was not written yet (record() returns before the write)."""
import hashlib
import json
import os
import struct
import time

MAGIC = b'KRJ3'
MAGIC_V2 = b'KRJ2'
PAGE = 4096


class JournalError(Exception):
    pass


def _fsync_path(path):
    """flush a file's cached writes to disk (FlushFileBuffers on Windows flushes the file, not only one handle)."""
    with open(path, 'r+b') as f:
        os.fsync(f.fileno())


def is_mixture(cur, a, b):
    """every byte of cur comes from the same place in a or in b (a torn write of b over a)."""
    n = len(cur)
    if len(a) != n or len(b) != n:
        return False
    for p in range(0, n, PAGE):
        c, x, y = cur[p:p + PAGE], a[p:p + PAGE], b[p:p + PAGE]
        if c != x and c != y and any(ci != xi and ci != yi for ci, xi, yi in zip(c, x, y)):
            return False
    return True


def shares_pages(cur, a, size=512):
    """some aligned piece of cur still holds a's bytes (evidence of a torn write when the other side is unknown)."""
    if len(cur) != len(a):
        return False
    return any(cur[p:p + size] == a[p:p + size] and a[p:p + size].count(a[p:p + 1]) < size
               for p in range(0, len(a), size))


class Journal:
    def __init__(self, state_dir, game_dir=None, info=None):
        self.info = dict(info or {})             # game_version / buildid of the game this transaction belongs to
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
                              game_dir=self.game_dir, **self.info), ensure_ascii=False).encode('utf-8')
        f = open(self.path, 'wb')
        f.write(MAGIC + struct.pack('<I', len(hdr)) + hdr)
        f.flush()
        os.fsync(f.fileno())
        self._f = f
        self._touched = {}
        self._txn_records = 0
        self.tag = self._last_tag = str(tag)

    def record(self, cas_abs_path, off, before_bytes, after=None, redo=False):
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
        x = bytes(after) if after is not None else b''
        if after is not None and len(x) != len(b):
            raise JournalError('journal: before/after length differs')
        try:
            size = os.path.getsize(ap)
        except OSError:
            size = None
        d = dict(p=ap, r=rel, o=int(off), n=len(b), z=size, h=hashlib.sha256(b + x).hexdigest())
        if after is not None:
            d['a'] = True
        if redo:
            d['g'] = 'after'
        meta = json.dumps(d, ensure_ascii=False).encode('utf-8')
        self._f.write(b'R' + struct.pack('<I', len(meta)) + meta + b + x)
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
        if len(data) < 8 or data[:4] not in (MAGIC, MAGIC_V2):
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
            e = s + meta['n'] * (2 if meta.get('a') else 1)
            if e > len(data):
                torn = True
                break
            b = data[s:e]
            if hashlib.sha256(b).hexdigest() != meta['h']:
                torn = True
                break
            recs.append((meta, b[:meta['n']], b[meta['n']:] if meta.get('a') else None))
            pos = e
        return hdr, recs, torn

    def _set_aside(self, why):
        """keep the journal for support, but out of the way. -> new name or None"""
        name = 'journal_%s_%s.bin' % (why, time.strftime('%Y%m%d_%H%M%S'))
        try:
            os.replace(self.path, os.path.join(self.dir, name))
            return name
        except OSError:
            self._clear()
            return None

    def recover(self, game_dir=None, explain=None, same_build=False):
        """-> None (nothing to do) or {'tag', 'started', 'restored', 'untouched', 'skipped': [(rel, off, len)], 'torn',
        'damaged', 'kept_as'}.
        explain(rel, off, before) -> None | {'after': bytes|None, 'after_sha': sha|None, 'redo': bool}: for old journals
        without the after bytes. Raises OSError only when a file cannot be opened/written (the journal is kept)."""
        if self._f is not None:
            raise JournalError('journal: recover() while a transaction is open')
        if not os.path.exists(self.path):
            return None
        try:
            hdr, recs, torn = self._read()
        except JournalError:
            return dict(tag='?', started='?', restored=0, untouched=0, skipped=[], torn=True, damaged=True,
                        kept_as=self._set_aside('damaged'))
        gd = game_dir or self.game_dir or hdr.get('game_dir')
        restored = untouched = 0
        skipped = []
        files = {}
        try:
            for meta, before, after in reversed(recs):
                p, off, n = meta['p'], meta['o'], meta['n']
                if meta.get('r') and gd:
                    p = os.path.join(gd, *meta['r'].split('/'))
                name = meta.get('r') or os.path.basename(p)
                redo = meta.get('g') == 'after'
                after_sha = None
                if after is None and explain is not None:
                    ex = explain(name, off, before) or {}
                    after, after_sha, redo = ex.get('after'), ex.get('after_sha'), bool(ex.get('redo'))
                    if after is not None and len(after) != n:
                        after = None
                if not os.path.exists(p):
                    skipped.append((name, off, n))
                    continue
                key = os.path.normcase(p)
                if key not in files:
                    files[key] = (open(p, 'r+b'), os.path.getsize(p))
                f, size = files[key]
                f.seek(off)
                cur = f.read(n)
                goal = after if (redo and after is not None) else before
                if cur == goal or (redo and after is None and cur == before):
                    untouched += 1
                    continue
                known = cur == before or (after is not None and cur == after) or \
                    (after_sha is not None and len(cur) == n and hashlib.sha256(cur).hexdigest() == after_sha)
                if redo and after is None and known:          # the originals are already back
                    untouched += 1
                    continue
                if not known and len(cur) == n and meta.get('z') in (None, size):
                    if after is not None:
                        known = is_mixture(cur, before, after)
                    else:
                        known = bool(same_build) and shares_pages(cur, before)
                if not known:
                    skipped.append((name, off, n))
                    continue
                f.seek(off)
                f.write(goal)
                restored += 1
            for f, _ in files.values():
                f.flush()
                os.fsync(f.fileno())
        finally:
            for f, _ in files.values():
                f.close()
        kept = None
        if skipped:
            kept = self._set_aside('skipped')
        else:
            self._clear()
        return dict(tag=hdr.get('tag'), started=hdr.get('started'), restored=restored, untouched=untouched,
                    skipped=skipped, torn=torn, damaged=False, kept_as=kept)
