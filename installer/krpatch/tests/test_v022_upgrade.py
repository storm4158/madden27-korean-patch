"""Tests for what was added after 0.2.1 (synthetic game folder): recovery that never writes over an updated game, honest
uninstall, installing a new text.krp over the results of an older one, damaged backup index, two game folders.
    python -m unittest discover -s installer/krpatch/tests -v"""
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from test_v02_core import (GameCase, CAS_A, CAS_B, CAS_C, CAS_O, DIST2, sha, rfile, wfile, blocks, diffs, write_krp,  # noqa: E402
                           statefile, Patcher, BlobStore, make_game)
from krpatch.journal import Journal, is_mixture  # noqa: E402
from krpatch import PatchError, PatchCancelled, report  # noqa: E402

BASE_DEPS = [i for i in range(13) if i > 1]


def make_v2(g, path, change, drop=(), split=None):
    """a newer text.krp for the same game: the writes in `change` get another result. -> {id: new bytes}"""
    ws, seg, regions = [], bytearray(), {}
    for w in g['writes']:
        i = w['id']
        if i in drop:
            continue
        orig, new = g['regions'][i]
        w = dict(w)
        if w['alias_of'] is not None:
            regions[i] = regions[w['alias_of']]
            w['post'] = sha(regions[i][1])
            ws.append(w)
            continue
        ob, _ = blocks.parse(orig)
        P0 = blocks.decode(orig, ob, None)
        old, _ = blocks.parse(new)
        P1 = bytearray(blocks.decode(new, old, None))
        if i in change:
            for p in (30, len(P1) // 2, len(P1) - 60):
                P1[p:p + 12] = '새글자다'.encode()
        P1 = bytes(P1)
        d = diffs.cdiff_encode(diffs.cdiff_make(P0, P1))
        n = blocks.encode(b'', [], P1, w['recipe'], 16, None)
        w.update(m='cdiff', d=[0, len(seg), len(d)], post=sha(n))
        seg += d
        regions[i] = (orig, n)
        ws.append(w)
    man = dict(g['man'], patch_version='0.3.test', writes=ws)
    write_krp(path, man, [('T', bytes(seg))], preset=1)
    return {i: r[1] for i, r in regions.items()}


class UpgradeCase(GameCase):
    captions = False

    def v2(self, change, drop=()):
        self.krp2 = os.path.join(self.root, 'v2', 'text.krp')
        os.makedirs(os.path.dirname(self.krp2), exist_ok=True)
        self.new = make_v2(self.g, self.krp2, change, drop)
        self.expect2 = {c: bytearray(b) for c, b in self.g['orig'].items()}
        for w in self.g['writes']:
            if w['id'] in self.new:
                self.expect2[w['cas']][w['off']:w['off'] + w['len']] = self.new[w['id']]

    def p2(self, **kw):
        return Patcher(krp_path=self.krp2, wmx_path=self.g['wmx'], game_dir=self.gd, state_root=self.sr, jobs=1, allow_running=True,
                       old_krps=[self.g['krp']], **kw)

    def kind(self, wid):
        w = self.g['writes'][wid]
        b = self.region(w['cas'], w['off'], w['len'])
        o, n = self.g['regions'][wid]
        return 'orig' if b == o else 'same' if b == n == self.new.get(wid) else 'old' if b == n else \
            'new' if b == self.new.get(wid) else '??'

    def kinds(self):
        return [self.kind(i) for i in range(13)]

    def assert_new(self):
        for c, b in self.expect2.items():
            self.assertEqual(self.cas(c), bytes(b), c)

    def assert_consistent(self, base_changed):
        """no text on top of the wrong font; nothing half-written"""
        k = self.kinds()
        self.assertNotIn('??', k)
        self.assertEqual(k[0] == 'orig', k[1] == 'orig')
        if base_changed:
            self.assertIn({k[0], k[1]}, ({'orig'}, {'old'}, {'new'}, {'old', 'same'}, {'new', 'same'}))
            fonts = 'orig' if 'orig' in k[:2] else 'old' if 'old' in k[:2] else 'new'
            for i in BASE_DEPS:
                self.assertIn(k[i], {'orig': ('orig',), 'old': ('orig', 'old', 'same'), 'new': ('orig', 'new', 'same')}[fonts],
                              (i, k))
        self.assertEqual(k[6] == 'orig', k[7] == 'orig')
        self.assertFalse('old' in (k[6], k[7]) and 'new' in (k[6], k[7]), k)

    def cli(self, cmd, krp, crash=None, cwd=DIST2):
        env = dict(os.environ, PYTHONIOENCODING='utf-8', PYTHONDONTWRITEBYTECODE='1')
        env.pop('KRPATCH_TEST_CRASH_AFTER', None)
        if crash is not None:
            env['KRPATCH_TEST_CRASH_AFTER'] = str(crash)
        r = subprocess.run([sys.executable, '-m', 'krpatch', cmd, '--krp', krp, '--game-dir', self.gd, '--state-root', self.sr,
                            '-j', '1', '--text-only', '--allow-running'], cwd=cwd, env=env, capture_output=True, timeout=300)
        return r.returncode, (r.stdout + r.stderr).decode('utf-8', 'replace')


class TestUpgrade(UpgradeCase):
    def test_text_only_change(self):
        self.patcher().install()
        self.v2({2, 5, 6})
        s = self.p2().scan(components=('text',))['text']
        self.assertEqual((s['upgraded'], s['applied'], s['already'], s['skipped_total']), (3, 3, 10, 0))
        r = self.p2().install(components=('text',))
        self.assertEqual(r['message']['code'], 'complete', r['message'])
        self.assertEqual((r['text']['upgraded'], r['text']['applied'], r['text']['already'], r['text']['rewritten']), (3, 3, 10, 1))   # 7 goes with its pair 6
        self.assert_new()
        r = self.p2().install(components=('text',))
        self.assertEqual((r['action'], r['text']['already'], r['text']['upgraded']), ('already', 13, 0))
        u = self.p2().uninstall(components=('text',))
        self.assertEqual(u['message']['code'], 'complete', u['message'])
        self.assert_all('orig')

    def test_base_change_rewrites_dependents(self):
        self.patcher().install()
        self.v2({0, 3, 8})
        r = self.p2().install(components=('text',))
        self.assertEqual(r['message']['code'], 'complete', r['message'])
        self.assertEqual((r['text']['upgraded'], r['text']['skipped_total']), (3, 0))
        self.assertEqual(r['text']['rewritten'], 10)
        self.assert_new()
        self.p2().uninstall(components=('text',))
        self.assert_all('orig')

    def test_dropped_write_goes_back_to_original(self):
        self.patcher().install()
        self.v2({2}, drop={4})
        r = self.p2().install(components=('text',))
        self.assertEqual(r['message']['code'], 'complete', r['message'])
        self.assert_new()
        self.p2().uninstall(components=('text',))
        self.assert_all('orig')

    def test_other_extent_same_place(self):
        """the new patch covers a longer stretch than the old one"""
        self.patcher().install()
        self.v2({2})
        from krpatch.krpfile import Krp
        k = Krp(self.krp2)
        m, seg = k.manifest, k.segment_bytes(0)
        w = m['writes'][2]
        orig = self.g['orig'][w['cas']][w['off']:w['off'] + w['len'] + 100]
        new = self.new[2] + orig[-100:]
        w.update(len=w['len'] + 100, pre=sha(orig), post=sha(new))
        # assembled as one opaque piece: build it by hand through the stream folder
        write_krp(self.krp2, m, [('T', seg)], preset=1)
        import krpatch.builder as B
        real = B.run

        def run(ctx, recs, *a, **kw):
            mine = [r for r in recs if r['id'] == 2]
            out = real(ctx, [r for r in recs if r['id'] != 2], *a, **kw)
            for r in mine:
                self.assertEqual(B.read_original(ctx, r), orig)          # from the backup, composed
                wfile(ctx.stream_path(2), new)
                out['results'][2] = sha(new)
            return out
        B.run = run
        try:
            r = self.p2().install(components=('text',))
        finally:
            B.run = real
        self.assertEqual(r['message']['code'], 'complete', r['message'])
        self.assert_new()
        self.p2().uninstall(components=('text',))
        self.assert_all('orig')

    def lose_backup(self, wid):
        st = BlobStore(os.path.join(self.sr, 'backup'))
        st.index['blobs'].pop(self.g['writes'][wid]['pre'])
        wfile(st.index_path, json.dumps(st.index).encode())

    def test_one_text_without_backup_stays_old(self):
        self.patcher().install()
        self.v2({2, 5})
        self.lose_backup(2)
        r = self.p2().install(components=('text',))
        self.assertEqual((self.kind(2), self.kind(5)), ('old', 'new'))
        self.assertEqual((r['text']['old_kept'], r['text']['skipped']), (1, {'old': 1}))
        self.assertIn('무결성', r['message']['text'])
        self.assertNotEqual(r['message']['code'], 'complete')

    def test_font_without_backup_keeps_everything_old(self):
        self.patcher().install()
        self.v2({0, 2, 5})
        self.lose_backup(0)
        self.p2().install(components=('text',))
        k = self.kinds()
        self.assertEqual((k[0], k[2], k[5]), ('old', 'old', 'old'))
        self.assertNotIn('orig', k)
        self.assertNotIn('new', k)

    def test_text_without_backup_blocks_font_exchange(self):
        self.patcher().install()
        self.v2({0, 2, 5})
        self.lose_backup(2)
        self.p2().install(components=('text',))
        self.assertNotIn('new', self.kinds())
        self.assertNotIn('orig', self.kinds())

    def test_state_lost_uses_previous_krp(self):
        self.patcher().install()
        shutil.rmtree(os.path.join(self.sr, 'state'))
        self.v2({0, 2})
        r = self.p2().install(components=('text',))
        self.assertEqual(r['message']['code'], 'complete', r['message'])
        self.assert_new()

    def test_build_mismatch_in_new_font_keeps_old(self):
        self.patcher().install()
        self.v2({0, 2})
        import krpatch.builder as B
        real = B.run

        def run(ctx, recs, *a, **kw):
            out = real(ctx, recs, *a, **kw)
            if any(r['id'] == 0 for r in recs):
                wfile(ctx.stream_path(0), b'x' * 100)
            return out
        B.run = run
        try:
            self.p2().install(components=('text',))
        finally:
            B.run = real
        self.assertEqual((self.kind(0), self.kind(2)), ('old', 'old'))
        self.assertNotIn('orig', self.kinds())

    def test_game_update_changed_one_font_member(self):
        """old fonts are half gone: no Korean text may stay"""
        self.patcher().install()
        self.corrupt(1)
        self.v2({0, 2})
        self.p2().install(components=('text',))
        k = self.kinds()
        self.assertEqual(k[1], '??')
        self.assertEqual({k[i] for i in range(13) if i != 1}, {'orig'})

    def _crash_everywhere(self, change):
        self.patcher().install()
        self.v2(change)
        snap = os.path.join(self.root, 'snap')
        shutil.copytree(self.gd, os.path.join(snap, 'g'))
        shutil.copytree(self.sr, os.path.join(snap, 's'))
        n = 0
        while True:
            for a, b in (('g', self.gd), ('s', self.sr)):
                shutil.rmtree(b)
                shutil.copytree(os.path.join(snap, a), b)
            rc, out = self.cli('install', self.krp2, crash=n)
            if rc != 97:
                self.assertEqual(rc, 0, out)
                break
            self.assertLessEqual(self.kinds().count('??'), 1)
            shutil.rmtree(os.path.join(snap, 'c'), ignore_errors=True)
            shutil.copytree(self.gd, os.path.join(snap, 'c', 'g'))
            shutil.copytree(self.sr, os.path.join(snap, 'c', 's'))
            self.p2().recover()
            self.assert_consistent(bool({0, 1} & change))
            then = n % 3
            if then == 0:                                         # newer installer again
                rc, out = self.cli('install', self.krp2)
                self.assertEqual(rc, 0, out)
                self.assert_new()
            elif then == 1:                                       # uninstall instead (journal still there)
                for a, b in (('g', self.gd), ('s', self.sr)):
                    shutil.rmtree(b)
                    shutil.copytree(os.path.join(snap, 'c', a), b)
                rc, out = self.cli('uninstall', self.krp2)
                self.assertEqual(rc, 0, out)
                self.assert_all('orig')
            else:
                rc, out = self.cli('install', self.krp2)
                self.assert_new()
                rc, out = self.cli('uninstall', self.krp2)
                self.assert_all('orig')
            n += 1
        return n

    def test_kill_at_every_write_text(self):
        self.assertEqual(self._crash_everywhere({2, 6, 11}), 10)

    def test_kill_at_every_write_fonts(self):
        self.assertEqual(self._crash_everywhere({0, 3, 8}), 26)

    def test_cancel_during_exchange(self):
        self.patcher().install()
        self.v2({0, 3})
        import threading
        ev = threading.Event()
        p = self.p2(cancel=ev)
        orig = p._run_txns

        def run(j, txns, data, exp, stage, counter, redo=False):
            if stage == 'write':
                ev.set()
            return orig(j, txns, data, exp, stage, counter, redo=redo)
        p._run_txns = run
        with self.assertRaises(PatchCancelled):
            p.install(components=('text',))
        self.assert_consistent(True)
        r = self.p2().install(components=('text',))
        self.assertEqual(r['message']['code'], 'complete', r['message'])
        self.assert_new()


class TestCaptionsUntouched(UpgradeCase):
    captions = True

    def test_new_text_leaves_captions_alone(self):
        self.patcher().install()
        self.v2({0, 2})
        import fake_wmxengine
        r = self.p2(wmx_engine=fake_wmxengine).install()
        self.assertEqual((r['captions']['applied'], r['captions']['already']), (0, 6))
        self.assertNotIn('apply_result', r['captions'])
        u = self.p2(wmx_engine=fake_wmxengine).uninstall()
        self.assertEqual(u['message']['code'], 'complete', u['message'])
        self.assert_all('orig')


# ====================================================================== recovery against a changed game
class TestRecoverUpdatedGame(UpgradeCase):
    def update(self, cut=1000):
        upd = {}
        for c, b in self.g['orig'].items():
            upd[c] = (b'\xAB' * cut + b) if c in (CAS_A, CAS_B) else b
            wfile(os.path.join(self.gd, *c.split('/')), upd[c])
        return upd

    def as_old_journal(self):
        """rewrite the journal on disk in the 0.2.1 format (before bytes only)"""
        p = os.path.join(self.sr, 'state', 'journal.bin')
        hdr, recs, _ = Journal(os.path.join(self.sr, 'state'))._read()
        h = json.dumps({k: hdr.get(k) for k in ('tag', 'started', 'pid', 'game_dir')}).encode()
        out = b'KRJ2' + struct.pack('<I', len(h)) + h
        for m, b, a in recs:
            x = json.dumps(dict(p=m['p'], r=m['r'], o=m['o'], n=m['n'], h=sha(b))).encode()
            out += b'R' + struct.pack('<I', len(x)) + x + b
        wfile(p, out)

    def test_update_after_interrupted_install(self):
        for old in (False, True):
            for op in ('install', 'uninstall'):
                with self.subTest(old=old, op=op):
                    self.tearDown()
                    self.setUp()
                    self.assertEqual(self.cli('install', self.g['krp'], crash=1)[0], 97)
                    if old:
                        self.as_old_journal()
                    upd = self.update()
                    r = self.patcher().recover()
                    self.assertEqual(r['restored'], 0)
                    self.assertGreater(len(r['skipped']), 0)
                    for c, b in upd.items():
                        self.assertEqual(self.cas(c), b, c)
                    self.assertFalse(os.path.exists(os.path.join(self.sr, 'state', 'journal.bin')))
                    getattr(self.patcher(), op)()
                    u = self.patcher().uninstall()
                    self.assertEqual(u['message']['code'], 'complete', u['message'])
                    for c, b in upd.items():
                        self.assertEqual(self.cas(c), b, c)

    def test_missing_file_and_damaged_journal_do_not_block(self):
        self.cli('install', self.g['krp'], crash=1)
        os.remove(os.path.join(self.gd, *CAS_A.split('/')))
        self.patcher().install()
        self.patcher().uninstall()
        wfile(os.path.join(self.sr, 'state', 'journal.bin'), b'garbage' * 9)
        r = self.patcher().recover()
        self.assertTrue(r['damaged'])
        self.assertIsNone(self.patcher().recover())

    def test_integrity_check_after_interrupted_uninstall(self):
        for old in (False, True):
            with self.subTest(old=old):
                self.tearDown()
                self.setUp()
                self.patcher().install()
                self.assertEqual(self.cli('uninstall', self.g['krp'], crash=1)[0], 97)
                if old:
                    self.as_old_journal()
                for c, b in self.g['orig'].items():
                    wfile(os.path.join(self.gd, *c.split('/')), b)
                self.patcher().recover()
                self.assert_all('orig')

    def test_old_journal_same_build_is_still_undone(self):
        for op in ('install', 'uninstall'):
            for n in range(0, 13, 3):
                with self.subTest(op=op, n=n):
                    self.tearDown()
                    self.setUp()
                    if op == 'uninstall':
                        self.patcher().install()
                    self.assertEqual(self.cli(op, self.g['krp'], crash=n)[0], 97)
                    self.as_old_journal()
                    self.patcher().recover()
                    self.assertNotIn('other', {self.state_of(i) for i in range(13)})
                    self.patcher().uninstall()
                    self.assert_all('orig')

    def test_mixture(self):
        a, b = os.urandom(9000), os.urandom(9000)
        self.assertTrue(is_mixture(b[:5000] + a[5000:], a, b))
        self.assertTrue(is_mixture(a[:4096] + b[4096:8192] + a[8192:], a, b))
        self.assertFalse(is_mixture(b'\1' + a[:-1], a, b))
        self.assertFalse(is_mixture(os.urandom(9000), a, b))


# ====================================================================== honest uninstall
class TestHonestUninstall(UpgradeCase):
    def test_foreign_content_is_reported(self):
        for i in range(13):
            self.corrupt(i)
        u = self.patcher().uninstall()
        self.assertEqual((u['message']['code'], u['text']['unknown']), ('unverified', 13))
        u = self.patcher().uninstall(verified=True)
        self.assertEqual(u['message']['code'], 'complete')

    def test_unknown_keeps_backup_until_verified(self):
        self.patcher().install()
        self.corrupt(4)
        before = self.cas(CAS_B)[self.g['writes'][4]['off']:][:50]
        u = self.patcher().uninstall()
        self.assertEqual((u['message']['code'], u['text']['unknown'], u['text']['restored']), ('unverified', 1, 12))
        self.assertGreater(BlobStore(os.path.join(self.sr, 'backup')).count(), 0)
        self.assertEqual(self.cas(CAS_B)[self.g['writes'][4]['off']:][:50], before)
        w = self.g['writes'][4]
        self.put(w['cas'], w['off'], self.g['regions'][4][0])               # store repaired it
        u = self.patcher().uninstall()
        self.assertEqual(u['message']['code'], 'complete')
        self.assertEqual(BlobStore(os.path.join(self.sr, 'backup')).count(), 0)
        self.assert_all('orig')

    def test_moved_results_are_found_and_undone(self):
        self.patcher().install()
        b = self.cas(CAS_B)
        wfile(os.path.join(self.gd, *CAS_B.split('/')), b'\xAB' * 1000 + b)
        u = self.patcher().uninstall()
        self.assertEqual(u['message']['code'], 'complete', u['message'])
        self.assertEqual(u['text']['moved'], 6)
        self.assertEqual(self.cas(CAS_B), b'\xAB' * 1000 + self.g['orig'][CAS_B])

    def test_moved_results_then_new_version(self):
        self.patcher().install()
        b = self.cas(CAS_B)
        wfile(os.path.join(self.gd, *CAS_B.split('/')), b'\xAB' * 1000 + b)
        self.v2({1, 4})
        r = self.p2().install(components=('text',))
        self.assertEqual(r['message']['code'], 'complete', r['message'])
        self.assertEqual(self.cas(CAS_B), b'\xAB' * 1000 + bytes(self.expect2[CAS_B]))
        self.p2().uninstall(components=('text',))
        self.assertEqual(self.cas(CAS_B), b'\xAB' * 1000 + self.g['orig'][CAS_B])


class TestAnchors(unittest.TestCase):
    def test_one_pass_search_equals_plain_search(self):
        import random
        from krpatch import textcore
        rng = random.Random(3)
        an = [bytes([0, 1, 0, 0, 0x11, 0x70]) + rng.randbytes(6) for _ in range(60)] + [rng.randbytes(12) for _ in range(3)]
        data = bytearray(rng.randbytes(200000))
        for a in an:
            for _ in range(3):
                p = rng.randrange(0, len(data) - 12)
                data[p:p + 12] = a
        p = os.path.join(tempfile.gettempdir(), 'krp2_anchor_%d.bin' % os.getpid())
        wfile(p, bytes(data))
        old = textcore.CHUNK
        try:
            for textcore.CHUNK in (old, 997):
                hits, ok = textcore.find_anchors(p, an)
                self.assertTrue(ok)
                for a in an:
                    self.assertEqual(sorted(hits[a]), [i for i in range(len(data) - 11) if data[i:i + 12] == a])
        finally:
            textcore.CHUNK = old
            os.remove(p)


# ====================================================================== backup, folders, record
class TestStore(UpgradeCase):
    def test_damaged_index_is_rebuilt(self):
        for op in ('install', 'uninstall'):
            self.patcher().install()
            wfile(os.path.join(self.sr, 'backup', 'backup_index.json'), b'\0' * 500)
            r = getattr(self.patcher(), op)()
            self.assertEqual(r['message']['code'], 'complete', r['message'])
        self.assert_all('orig')

    def test_two_game_folders(self):
        g2 = os.path.join(self.root, '두 번째', 'Madden NFL 27')
        shutil.copytree(self.gd, g2)
        g1 = self.gd
        self.patcher().install()
        self.gd = g2
        self.patcher().install()
        self.assertEqual(self.patcher().uninstall()['message']['code'], 'complete')
        self.assert_all('orig')
        self.gd = g1
        self.assert_all_text_new()
        self.assertEqual(self.patcher().uninstall()['message']['code'], 'complete')
        self.assert_all('orig')
        self.assertEqual(BlobStore(os.path.join(self.sr, 'backup')).count(), 0)

    def assert_all_text_new(self):
        self.assertEqual({self.state_of(i) for i in range(13)}, {'post'})

    def test_moved_game_folder_keeps_state(self):
        self.patcher().install()
        g2 = os.path.join(self.root, 'other lib', 'Madden NFL 27')
        shutil.move(self.gd, g2)
        self.gd = g2
        self.assertEqual(self.patcher().uninstall()['message']['code'], 'complete')
        self.assert_all('orig')

    def test_no_space_while_writing(self):
        p = self.patcher()
        import errno
        from krpatch import journal as J
        real, n = J.Journal.sync, [0]

        def sync(s):
            n[0] += 1
            if n[0] == 3:
                raise OSError(errno.ENOSPC, 'No space left on device')
            return real(s)
        J.Journal.sync = J.Journal.flush = sync
        try:
            with self.assertRaises(PatchError) as cm:
                p.install()
        finally:
            J.Journal.sync = J.Journal.flush = real
        self.assertIn('공간', str(cm.exception))
        self.assertIsNone(self.patcher().status()['journal'])
        self.assertNotIn('other', {self.state_of(i) for i in range(13)})
        self.patcher().install()
        self.assert_all_text_new()

    def test_record_has_no_account_name(self):
        from unittest import mock
        prof = r'C:\Users\Hong Gildong'
        env = dict(USERPROFILE=prof, LOCALAPPDATA=prof + r'\AppData\Local', USERNAME='Hong Gildong', APPDATA='', OneDrive='')
        rec = dict(a=prof + r'\Desktop\x.lnk', b=[dict(t='설치 위치 C:/Users/Hong Gildong/AppData/Local/MaddenKR (1 MB)')],
                   c=r'c:\users\HONGGI~1\AppData\Local\Temp\q', d=r'C:\Users\Public\x', e=3, f='D:\\Games\\Hong Gildong\\Madden')
        with mock.patch.dict(os.environ, env):
            s = json.dumps(report.mask_all(rec), ensure_ascii=False)
        self.assertNotIn('Hong', s)
        self.assertNotIn('HONGGI', s)
        self.assertIn('Public', s)


if __name__ == '__main__':
    unittest.main()
