"""Unit tests: diff apply, block recompress, state classification, journal recovery (crash mid-write).
    python -m unittest discover -s tools/dist/tests -v
Synthetic game folders are created in a temp dir; the Kraken test uses the Oodle DLL of the mirror (read-only) if present."""
import hashlib
import json
import os
import random
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
DIST = os.path.dirname(HERE)
sys.path.insert(0, DIST)
from krpatch import blocks, diffs, nested, Patcher, PatchError  # noqa: E402
from krpatch.krpfile import write_krp, Krp  # noqa: E402
from krpatch.backup import BackupStore  # noqa: E402

OODLE = os.environ.get('KRPATCH_TEST_OODLE', r'D:\MaddenMirror_26919752\oo2core_9_win64.dll')
sha = lambda b: hashlib.sha256(b).hexdigest()


def wfile(path, data, mode='wb'):
    with open(path, mode, **({} if 'b' in mode else {'encoding': 'utf-8'})) as f:
        f.write(data)


def rfile(path):
    with open(path, 'rb') as f:
        return f.read()


def text_bytes(rng, n):
    words = [b'football', b'quarterback', b'touchdown', b'\xed\x95\x9c\xea\xb8\x80', b'franchise', b'kick', b' ', b'\n']
    out = bytearray()
    while len(out) < n:
        out += rng.choice(words)
    return bytes(out[:n])


class TestDiffs(unittest.TestCase):
    def test_pdiff_roundtrip(self):
        rng = random.Random(1)
        a = bytes(rng.randrange(256) for _ in range(20000))
        b = bytearray(a)
        for _ in range(60):
            p = rng.randrange(len(b) - 50)
            for k in range(rng.randrange(1, 40)):
                b[p + k] = rng.randrange(256)
        b = bytes(b)
        r = diffs.pdiff_make(a, b, merge=4)
        enc = diffs.pdiff_encode(r)
        self.assertEqual(diffs.pdiff_apply(a, enc), b)
        self.assertEqual(diffs.pdiff_apply(a, b''), a)
        with self.assertRaises(ValueError):
            diffs.pdiff_apply(a[:10], enc)

    def test_cdiff_roundtrip_with_shift(self):
        rng = random.Random(2)
        a = text_bytes(rng, 50000)
        b = a[:1000] + '한국어 번역 문장'.encode() + a[1000:30000] + a[31000:] + b'tail'
        ops = diffs.cdiff_make(a, b)
        enc = diffs.cdiff_encode(ops)
        self.assertEqual(diffs.cdiff_apply(a, enc), b)
        self.assertLess(sum(len(x) for x in diffs.cdiff_literals(enc)), 200)
        self.assertEqual(diffs.cdiff_apply(a, diffs.cdiff_encode([])), b'')

    def test_ftc_rebuild(self):
        import zlib
        rng = random.Random(3)
        F1 = text_bytes(rng, 300000)
        z = nested.ftc_build(F1, 3, 70000)
        self.assertEqual(zlib.decompress(z), F1)
        self.assertEqual(nested.ftc_kr(z), (3, 70000))
        F, n = nested.ftc_split(z + b'TRAILER')
        self.assertEqual((F, n), (F1, len(z)))


@unittest.skipUnless(os.path.exists(OODLE), 'Oodle DLL not available')
class TestBlocks(unittest.TestCase):
    def test_kraken_recipe_reencode(self):
        from krpatch import oodle
        ok = oodle.get(OODLE)
        rng = random.Random(4)
        payload = text_bytes(rng, 65536 * 3 + 1234)
        params = [['o', 9, 2, None], ['p', 7, None, None], ['o', 9, 32, None], ['p', 9, None, None]]
        stream = bytearray()
        recipe = []
        for i, u in enumerate(range(0, len(payload), 65536)):
            blk = payload[u:u + 65536]
            c = ok.compress(blk, params[i])
            stream += blocks.hdr(len(blk), blocks.KRAKEN, len(c)) + c
            recipe.append(['K', len(blk), params[i], '1170'])
        stream = bytes(stream) + b'\0' * 13
        bl, end = blocks.parse(stream)
        self.assertEqual(len(bl), 4)
        self.assertEqual(blocks.decode(stream, bl, ok), payload)
        self.assertEqual(blocks.encode(stream, bl, payload, recipe, 13, ok), stream)
        # copy the first block, change the rest
        p2 = bytearray(payload)
        p2[70000:70010] = b'0123456789'
        r2 = [['C', 0]] + recipe[1:]
        out = blocks.encode(stream, bl, bytes(p2), r2, 0, ok)
        self.assertEqual(out[:bl[0][3] + 8], stream[:bl[0][3] + 8])
        self.assertEqual(blocks.decode(out, blocks.parse(out)[0], ok), bytes(p2))

    def test_stored_blocks(self):
        payload = os.urandom(65536 + 100)
        rec = [['R', 65536], ['R', 100]]
        s = blocks.encode(b'', [], payload, rec, 5, None)
        bl, _ = blocks.parse(s)
        self.assertEqual([b[1] for b in bl], [65536, 100])
        self.assertEqual(blocks.decode(s, bl, None), payload)


# ---------------------------------------------------------------- synthetic game + patch
def make_game(root, nreg=6, seed=7):
    """game folder with one cas file of stored-block regions + KRP whose writes are pdiff/cdiff on those regions."""
    rng = random.Random(seed)
    gd = os.path.join(root, 'Madden NFL 27')
    rel = 'Data/Win32/test/cas_01.cas'
    os.makedirs(os.path.join(gd, 'Data', 'Win32', 'test'))
    dll = os.urandom(4096)
    wfile(os.path.join(gd, 'oo2core_9_win64.dll'), dll)
    cas = bytearray(os.urandom(4000))
    writes = []
    seg = bytearray()
    expect = {}
    for i in range(nreg):
        P0 = text_bytes(rng, rng.randrange(3000, 90000))
        if i % 2 == 0:
            P1 = bytearray(P0)
            for _ in range(5):
                p = rng.randrange(len(P1) - 20)
                P1[p:p + 9] = '한글패치'.encode()[:9]
            P1 = bytes(P1)
            m = 'pdiff'
            d = diffs.pdiff_encode(diffs.pdiff_make(P0, P1))
        else:
            P1 = P0[:500] + '새 문장'.encode() + P0[520:]
            P1 = P1[:len(P0)] if len(P1) >= len(P0) else P1 + b' ' * (len(P0) - len(P1))
            m = 'cdiff'
            d = diffs.cdiff_encode(diffs.cdiff_make(P0, P1))
        rec0 = [['R', min(65536, len(P0) - u)] for u in range(0, len(P0), 65536)]
        orig = blocks.encode(b'', [], P0, rec0, 16, None)
        new = blocks.encode(b'', [], P1, rec0, 16, None)
        off = len(cas)
        cas += orig + os.urandom(rng.randrange(100, 3000))
        writes.append(dict(id=i, plan='T%d' % (i % 2), wi=i, cas=rel, off=off, len=len(orig), pre=sha(orig), post=sha(new),
                           plen=len(P1), tail=16, recipe=rec0, m=m, d=[0, len(seg), len(d)]))
        seg += d
        expect[i] = (orig, new)
    wfile(os.path.join(gd, *rel.split('/')), cas)
    man = dict(format=1, name='MaddenKR', patch_version='0.0.test', appid=3940610, buildid='1', game='test',
               oodle={'file': 'oo2core_9_win64.dll', 'sha256': sha(dll)}, cas=[{'path': rel, 'size': len(cas)}],
               plans=[{'name': 'T0', 'writes': 3, 'segment': 0}, {'name': 'T1', 'writes': 3, 'segment': 0}],
               fonts=None, writes=writes)
    krp = os.path.join(root, 'test.krp')
    write_krp(krp, man, [('T', bytes(seg))], preset=1)
    return gd, rel, krp, expect, bytes(cas)


class GameCase(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix='krpatch_test_')
        self.gd, self.rel, self.krp, self.expect, self.cas0 = make_game(self.root)
        self.bk = os.path.join(self.root, 'backup')
        self.casp = os.path.join(self.gd, *self.rel.split('/'))

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def patcher(self):
        return Patcher(self.krp, game_dir=self.gd, backup_dir=self.bk, jobs=1, allow_running=True)

    def cas(self):
        return rfile(self.casp)

    def installed_bytes(self):
        b = bytearray(self.cas0)
        p = self.patcher()
        for w in p.writes:
            b[w['off']:w['off'] + w['len']] = self.expect[w['id']][1]
        return bytes(b)


class TestStateAndInstall(GameCase):
    def test_container(self):
        k = Krp(self.krp)
        self.assertEqual(k.manifest['patch_version'], '0.0.test')
        self.assertEqual(len(k.segments), 1)

    def test_install_uninstall_roundtrip(self):
        p = self.patcher()
        st = p.status()
        self.assertEqual(st['overall'], 'original')
        r = p.install()
        self.assertEqual(r['action'], 'installed')
        self.assertEqual(self.cas(), self.installed_bytes())
        self.assertEqual(self.patcher().status()['overall'], 'installed')
        self.assertEqual(self.patcher().install()['action'], 'already')
        self.assertFalse(os.path.exists(os.path.join(self.bk, 'work')))
        r = self.patcher().uninstall()
        self.assertEqual(r['action'], 'uninstalled')
        self.assertEqual(self.cas(), self.cas0)
        self.assertEqual(self.patcher().status()['overall'], 'original')

    def test_dry_run_writes_nothing(self):
        r = self.patcher().install(dry_run=True)
        self.assertEqual(r['action'], 'dry-run')
        self.assertEqual(self.cas(), self.cas0)
        self.assertFalse(BackupStore(self.bk).exists())

    def test_unknown_region_refused(self):
        b = bytearray(self.cas0)
        w = self.patcher().writes[3]
        b[w['off'] + 100] ^= 0xFF
        wfile(self.casp, b)
        p = self.patcher()
        st = p.status()
        self.assertEqual(st['overall'], 'unknown')
        self.assertEqual(st['counts']['unknown'], 1)
        with self.assertRaises(PatchError):
            p.install()
        self.assertEqual(self.cas(), bytes(b))         # nothing written

    def test_partial_and_classification(self):
        b = bytearray(self.cas0)
        w = self.patcher().writes[2]
        b[w['off']:w['off'] + w['len']] = self.expect[2][1]
        wfile(self.casp, b)
        p = self.patcher()
        states = p.scan()
        self.assertEqual(states[2], 'installed')
        self.assertEqual(sum(1 for s in states.values() if s == 'original'), 5)
        self.assertEqual(p.summarize(states)[0], 'partial')
        p.install()
        self.assertEqual(self.cas(), self.installed_bytes())

    def test_build_mismatch_aborts_without_writes(self):
        k = Krp(self.krp)
        man = k.manifest
        man['writes'][4]['post'] = '0' * 64
        seg = k.segment_bytes(0)
        write_krp(self.krp, man, [('T', seg)], preset=1)
        with self.assertRaises(PatchError):
            self.patcher().install()
        self.assertEqual(self.cas(), self.cas0)
        self.assertFalse(os.path.exists(os.path.join(self.bk, 'journal.json')))

    def test_missing_cas_and_wrong_oodle(self):
        wfile(os.path.join(self.gd, 'oo2core_9_win64.dll'), b'x', 'ab')
        probs = self.patcher().check()
        self.assertTrue(any(p.code == 'oodle' and p.level == 'error' for p in probs))
        os.remove(self.casp)
        probs = self.patcher().check()
        self.assertTrue(any(p.code == 'cas_missing' for p in probs))


class TestJournalRecovery(GameCase):
    def run_cli(self, cmd, crash=None):
        env = dict(os.environ, PYTHONIOENCODING='utf-8')
        env.pop('KRPATCH_TEST_CRASH_AFTER', None)
        if crash is not None:
            env['KRPATCH_TEST_CRASH_AFTER'] = str(crash)
        return subprocess.run([sys.executable, '-m', 'krpatch', cmd, '--krp', self.krp, '--game-dir', self.gd, '--backup-dir', self.bk,
                               '-j', '1', '--allow-running'], cwd=DIST, env=env, capture_output=True, timeout=300)

    def crash_install(self, n=3):
        r = self.run_cli('install', crash=n)
        self.assertEqual(r.returncode, 97, r.stdout.decode('utf-8', 'replace') + r.stderr.decode('utf-8', 'replace'))
        self.assertTrue(os.path.exists(os.path.join(self.bk, 'journal.json')))
        p = self.patcher()
        st = p.scan()
        self.assertEqual(sorted(st.values()).count('installed'), n)
        self.assertEqual(sorted(st.values()).count('unknown'), 1)     # the torn region
        self.assertEqual(p.status()['overall'], 'interrupted')

    def test_crash_then_resume(self):
        self.crash_install()
        r = self.run_cli('install')
        self.assertEqual(r.returncode, 0, r.stdout.decode('utf-8', 'replace'))
        self.assertEqual(self.cas(), self.installed_bytes())
        self.assertFalse(os.path.exists(os.path.join(self.bk, 'journal.json')))

    def test_crash_then_revert_when_work_lost(self):
        self.crash_install()
        shutil.rmtree(os.path.join(self.bk, 'work'))
        p = self.patcher()
        self.assertEqual(p.recover('resume'), 'reverted')
        self.assertEqual(self.cas(), self.cas0)
        self.assertEqual(self.patcher().install()['action'], 'installed')
        self.assertEqual(self.cas(), self.installed_bytes())

    def test_crash_then_uninstall(self):
        self.crash_install()
        r = self.run_cli('uninstall')
        self.assertEqual(r.returncode, 0, r.stdout.decode('utf-8', 'replace'))
        self.assertEqual(self.cas(), self.cas0)

    def test_crash_during_uninstall(self):
        self.assertEqual(self.patcher().install()['action'], 'installed')
        r = self.run_cli('uninstall', crash=2)
        self.assertEqual(r.returncode, 97)
        self.assertEqual(self.patcher().status()['overall'], 'interrupted')
        r = self.run_cli('uninstall')
        self.assertEqual(r.returncode, 0, r.stdout.decode('utf-8', 'replace'))
        self.assertEqual(self.cas(), self.cas0)


class TestSteam(unittest.TestCase):
    def test_vdf(self):
        from krpatch import steam
        d = steam.parse_vdf('"libraryfolders"\n{\n "0"\n {\n  "path"  "D:\\\\SteamLibrary"\n  "apps" { "3940610" "123" }\n }\n}')
        self.assertEqual(d['libraryfolders']['0']['path'], 'D:\\SteamLibrary')
        a = steam.parse_vdf('"AppState"\n{\n "appid" "3940610"\n "StateFlags" "4"\n "installdir" "Madden NFL 27"\n "buildid" "26919752"\n}')
        self.assertEqual(a['appstate']['buildid'], '26919752')

    def test_info_for_dir(self):
        from krpatch import steam
        root = tempfile.mkdtemp()
        try:
            gd = os.path.join(root, 'steamapps', 'common', 'Madden NFL 27')
            os.makedirs(gd)
            wfile(os.path.join(root, 'steamapps', 'appmanifest_3940610.acf'), mode='w', data=
                '"AppState"\n{\n "appid" "3940610"\n "StateFlags" "4"\n "installdir" "Madden NFL 27"\n "buildid" "26919752"\n}')
            g = steam.info_for_dir(gd, 3940610)
            self.assertEqual((g.buildid, g.fully_installed), ('26919752', True))
        finally:
            shutil.rmtree(root)


if __name__ == '__main__':
    unittest.main()
