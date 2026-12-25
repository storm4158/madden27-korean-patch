"""v0.2 installer core unit tests (synthetic game folder, no real game data, no Oodle needed).
    python -m unittest discover -s installer/krpatch/tests -v      (from the repository root)
Covers: state judgement (pre/post/other), relocation (same shift, duplicates, other CAS, recorded positions),
bundles (BASE, R15 pair, KAIROS + requires, DUP alias), build mismatch, journal recovery (unit + killed process),
uninstall (order, missing backup keeps prerequisites), result messages, game-folder detection, running/locked checks."""
import hashlib
import json
import os
import random
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
PKG = os.path.dirname(HERE)
DIST2 = os.path.dirname(PKG)
sys.path.insert(0, DIST2)
sys.path.insert(0, HERE)
import krpatch  # noqa: E402
from krpatch import blocks, diffs, Patcher, PatchError, gamedir, textcore, statefile, report  # noqa: E402
from krpatch.krpfile import write_krp, Krp  # noqa: E402
from krpatch.journal import Journal  # noqa: E402
from krpatch.backup import BlobStore  # noqa: E402
import fake_wmxengine  # noqa: E402

sha = lambda b: hashlib.sha256(b).hexdigest()
GV = '1.0.141.59947'
D00 = 'Data/Win32/superbundlelayout/football_installpackage_00/'
ONL = 'Data/Win32/superbundlelayout/madden_installpackage_online/'
CAS_A = D00 + 'cas_01.cas'
CAS_B = D00 + 'cas_02.cas'
CAS_C = D00 + 'cas_03.cas'
CAS_O = ONL + 'cas_01.cas'


def wfile(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'wb') as f:
        f.write(data)


def rfile(path):
    with open(path, 'rb') as f:
        return f.read()


def text_bytes(rng, n, tag):
    words = [b'football', b'quarterback', b'touchdown', b'\xed\x95\x9c\xea\xb8\x80', b'franchise', b'kick', b' ', b'\n']
    out = bytearray(b'<%s>' % tag)
    while len(out) < n:
        out += rng.choice(words)
    return bytes(out[:n])


# write spec: (name, cas, bundle, requires, alias_of)
SPEC = [
    ('base_font', CAS_A, 'BASE', [], None),          # 0
    ('base_menu', CAS_B, 'BASE', [], None),          # 1
    ('cs1', CAS_A, None, ['BASE'], None),            # 2
    ('cs2', CAS_A, None, ['BASE'], None),            # 3
    ('tips', CAS_B, None, ['BASE'], None),           # 4
    ('splay', CAS_B, None, ['BASE'], None),          # 5
    ('r15_man', CAS_A, 'R15PAIR_2501dc8c', ['BASE'], None),   # 6
    ('r15_chunk', CAS_B, 'R15PAIR_2501dc8c', ['BASE'], None),  # 7
    ('kairos', CAS_B, 'KAIROS', ['BASE'], None),     # 8
    ('mgsr1', CAS_A, None, ['BASE', 'KAIROS'], None),  # 9
    ('mgsr2', CAS_B, None, ['BASE', 'KAIROS'], None),  # 10
    ('hint_src', CAS_A, 'DUP_buttonhint', ['BASE'], None),  # 11
    ('hint_dup', CAS_O, 'DUP_buttonhint', ['BASE'], 11),    # 12
]


def make_game(root, game_version=GV, krp_game_version=GV, seed=7, captions=True):
    """-> dict(gd, krp, wmx, data, orig{cas: bytes}, expect{cas: bytes}, regions{id: (orig, new)})"""
    rng = random.Random(seed)
    gd = os.path.join(root, 'Madden NFL 27')
    os.makedirs(os.path.join(gd, 'Data', 'Win32', 'superbundlelayout'))
    wfile(os.path.join(gd, 'Madden27.exe'), b'MZ')
    wfile(os.path.join(gd, '__Installer', 'installerdata.xml'),
          ('<DiPManifest><gameVersion version="%s" /></DiPManifest>' % game_version).encode())
    dll = rng.randbytes(4096)
    wfile(os.path.join(gd, 'oo2core_9_win64.dll'), dll)
    cas = {c: bytearray(rng.randbytes(3000)) for c in (CAS_A, CAS_B, CAS_C, CAS_O)}
    writes, seg, regions = [], bytearray(), {}
    for i, (name, c, bundle, req, alias) in enumerate(SPEC):
        if alias is not None:
            orig, new = regions[alias]
        else:
            P0 = text_bytes(rng, rng.randrange(2000, 30000), name.encode())
            P1 = bytearray(P0)
            for _ in range(4):
                p = rng.randrange(20, len(P1) - 20)
                P1[p:p + 9] = '한글패치'.encode()[:9]
            P1 = bytes(P1)
            rec0 = [['R', min(65536, len(P0) - u)] for u in range(0, len(P0), 65536)]
            orig = blocks.encode(b'', [], P0, rec0, 16, None)
            new = blocks.encode(b'', [], P1, rec0, 16, None)
            if i % 2:
                m, d = 'pdiff', diffs.pdiff_encode(diffs.pdiff_make(P0, P1))
            else:
                m, d = 'cdiff', diffs.cdiff_encode(diffs.cdiff_make(P0, P1))
        off = len(cas[c])
        cas[c] += orig + rng.randbytes(rng.randrange(200, 2000))
        w = dict(id=i, plan=name, wi=0, cas=c, off=off, len=len(orig), pre=sha(orig), post=sha(new),
                 anchor=orig[:12].hex(), bundle=bundle, requires=req, alias_of=alias)
        if alias is None:
            w.update(plen=len(P1), tail=16, recipe=rec0, m=m, d=[0, len(seg), len(d)])
            seg += d
        writes.append(w)
        regions[i] = (orig, new)
    for c, b in cas.items():
        wfile(os.path.join(gd, *c.split('/')), bytes(b))
    man = dict(format='KRP2', name='MaddenKR', patch_version='0.2.test', appid=3940610, buildid='27207998',
               target_build='27207998', game_version=krp_game_version, game='test',
               oodle={'file': 'oo2core_9_win64.dll', 'sha256': sha(dll)},
               cas=[{'path': c, 'size': len(b)} for c, b in cas.items()],
               plans=[{'name': s[0]} for s in SPEC], fonts=None, writes=writes)
    data = os.path.join(root, 'data')
    os.makedirs(data)
    krp = os.path.join(data, 'text.krp')
    write_krp(krp, man, [('T', bytes(seg))], preset=1)
    # captions: 6 small XOR rows in CAS_C (own file) and CAS_A (shared, like 00/cas_55)
    wrows = []
    cap = {}
    for k in range(6):
        c = CAS_C if k < 4 else CAS_A
        n = 300 + k
        b = cas[c]
        off = len(b)
        o = rng.randbytes(n)
        nw = rng.randbytes(n)
        b += o + rng.randbytes(100)
        x = bytes(a ^ z for a, z in zip(o, nw))
        wrows.append([c, off, n, sha(o), sha(nw), x.hex()])
        cap[k] = (c, off, o, nw)
    for c, b in cas.items():
        wfile(os.path.join(gd, *c.split('/')), bytes(b))
    wmx = None
    if captions:
        wmx = os.path.join(data, 'captions.wmx')
        with open(wmx, 'w', encoding='utf-8') as f:
            json.dump({'rows': wrows}, f)
    orig = {c: bytes(b) for c, b in cas.items()}
    expect = {c: bytearray(b) for c, b in cas.items()}
    for w in writes:
        expect[w['cas']][w['off']:w['off'] + w['len']] = regions[w['id']][1]
    for c, off, o, nw in cap.values():
        expect[c][off:off + len(o)] = nw
    return dict(gd=gd, krp=krp, wmx=wmx, data=data, orig=orig, expect={c: bytes(b) for c, b in expect.items()},
                regions=regions, writes=writes, man=man, seg=bytes(seg), cap=cap)


class GameCase(unittest.TestCase):
    captions = True

    def setUp(self):
        self.root = tempfile.mkdtemp(prefix='krp2_test_')
        self.g = make_game(self.root, captions=self.captions)
        self.gd = self.g['gd']
        self.sr = os.path.join(self.root, 'userdata')

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def patcher(self, **kw):
        kw.setdefault('wmx_engine', fake_wmxengine)
        return Patcher(data_dir=self.g['data'], game_dir=self.gd, state_root=self.sr, jobs=1, allow_running=True, **kw)

    def cas(self, c):
        return rfile(os.path.join(self.gd, *c.split('/')))

    def put(self, c, off, b):
        p = os.path.join(self.gd, *c.split('/'))
        with open(p, 'r+b') as f:
            f.seek(off)
            f.write(b)

    def corrupt(self, wid, at=100):
        w = self.g['writes'][wid]
        b = bytearray(self.cas(w['cas'])[w['off']:w['off'] + w['len']])
        b[at] ^= 0xFF
        self.put(w['cas'], w['off'], bytes(b))

    def region(self, c, off, ln):
        return self.cas(c)[off:off + ln]

    def state_of(self, wid):
        w = self.g['writes'][wid]
        b = self.region(w['cas'], w['off'], w['len'])
        return 'post' if sha(b) == w['post'] else 'pre' if sha(b) == w['pre'] else 'other'

    def assert_all(self, which):
        for c in self.g['orig']:
            self.assertEqual(self.cas(c), self.g[which][c], '%s differs from %s' % (c, which))


# ====================================================================== basic flow
class TestInstallFlow(GameCase):
    def test_scan_original(self):
        r = self.patcher().scan()
        self.assertEqual(r['text']['applied'], 13)
        self.assertEqual(r['text']['already'], 0)
        self.assertTrue(r['text']['base_ok'])
        self.assertEqual(r['captions']['pre'], 6)
        self.assertIs(r['version_match'], True)

    def test_install_reinstall_uninstall(self):
        r = self.patcher().install()
        self.assertEqual(r['action'], 'installed')
        self.assertEqual(r['message']['code'], 'complete', r['message'])
        self.assertEqual(r['text']['applied'], 13)
        self.assertEqual(r['text']['written_targets'], 13)
        self.assertEqual(r['captions']['applied'], 6)
        self.assert_all('expect')
        st = statefile.load_installed(statefile.Paths(self.sr))
        self.assertEqual(st['status'], 'installed')
        self.assertTrue(st['components']['text']['installed'])
        self.assertTrue(st['components']['captions']['installed'])
        self.assertEqual(st['relocated'], {})
        self.assertFalse(os.path.exists(os.path.join(self.sr, 'work')))
        self.assertFalse(os.path.exists(os.path.join(self.sr, 'state', 'journal.bin')))
        # second run: nothing to write
        r2 = self.patcher().install()
        self.assertEqual(r2['action'], 'already')
        self.assertEqual(r2['text']['applied'], 0)
        self.assertEqual(r2['text']['already'], 13)
        self.assertEqual(r2['captions']['applied'], 0)
        self.assertEqual(r2['message']['code'], 'complete')
        self.assert_all('expect')
        # uninstall
        u = self.patcher().uninstall()
        self.assertEqual(u['message']['code'], 'complete', u['message'])
        self.assertEqual(u['text']['restored'], 13)
        self.assert_all('orig')
        st = statefile.load_installed(statefile.Paths(self.sr))
        self.assertEqual(st['status'], 'uninstalled')
        self.assertFalse(BlobStore(os.path.join(self.sr, 'backup')).exists())

    def test_dry_run_writes_nothing(self):
        r = self.patcher().install(dry_run=True)
        self.assertEqual(r['action'], 'dry-run')
        self.assertEqual(r['text']['applied'], 13)
        self.assert_all('orig')
        self.assertFalse(BlobStore(os.path.join(self.sr, 'backup')).exists())

    def test_uninstall_without_krp_uses_state_table(self):
        self.patcher().install()
        os.remove(self.g['krp'])
        u = self.patcher().uninstall(components=('text',))
        self.assertEqual(u['text']['restored'], 13)
        for w in self.g['writes']:
            self.assertEqual(self.state_of(w['id']), 'pre')

    def test_text_only_and_record(self):
        r = self.patcher().install(components=('text',))
        self.assertNotIn('captions', r)
        p = self.patcher()
        p.scan()
        out = p.save_record(os.path.join(self.root, 'rec', 'record.json'), r)
        with open(out, encoding='utf-8') as f:
            d = json.load(f)
        self.assertEqual(d['result']['text']['applied'], 13)
        self.assertEqual(d['patch']['text']['writes'], 13)


class TestNoCaptionsData(GameCase):
    captions = False

    def test_text_only_when_wmx_missing(self):
        p = self.patcher()
        self.assertTrue(any(x.code == 'no_captions' for x in p.check()))
        r = p.install()
        self.assertTrue(r['captions']['missing_data'])
        self.assertIn('captions.wmx', r['message']['text'])
        self.assertEqual(r['text']['applied'], 13)


# ====================================================================== state / bundles
class TestBundles(GameCase):
    def install_text(self):
        return self.patcher().install()

    def test_other_region_skipped_only(self):
        self.corrupt(3)
        r = self.install_text()
        self.assertEqual(r['text']['skipped'], {'other': 1})
        self.assertEqual(self.state_of(3), 'other')
        for i in range(13):
            if i != 3:
                self.assertEqual(self.state_of(i), 'post', i)
        self.assertEqual(r['message']['code'], 'integrity')     # same game version, one location differs

    def test_base_member_changed_skips_all_text_keeps_captions(self):
        self.corrupt(1)
        r = self.install_text()
        self.assertFalse(r['text']['base_ok'])
        self.assertEqual(r['text']['applied'], 0)
        for i in range(13):
            self.assertNotEqual(self.state_of(i), 'post')
        self.assertEqual(r['captions']['applied'], 6)
        self.assertEqual(r['message']['code'], 'base_failed')
        self.assertIn('자막은 적용했습니다', r['message']['text'])

    def test_r15_pair(self):
        self.corrupt(7)
        r = self.install_text()
        self.assertEqual(self.state_of(6), 'pre')
        self.assertEqual(self.state_of(7), 'other')
        self.assertEqual(r['text']['skipped'], {'other': 1, 'bundle': 1})
        self.assertEqual(self.state_of(2), 'post')

    def test_kairos_and_dependents(self):
        self.corrupt(8)
        r = self.install_text()
        self.assertEqual(self.state_of(9), 'pre')
        self.assertEqual(self.state_of(10), 'pre')
        self.assertEqual(r['text']['skipped'], {'other': 1, 'requires': 2})
        for i in (0, 1, 2, 3, 4, 5, 6, 7, 11, 12):
            self.assertEqual(self.state_of(i), 'post', i)

    def test_dup_alias_one_side_changed(self):
        self.corrupt(12)
        self.install_text()
        self.assertEqual(self.state_of(11), 'pre')
        self.assertEqual(self.state_of(12), 'other')

    def test_alias_written_from_source_result(self):
        # source already applied (e.g. earlier run), copy still original -> alias gets the source's bytes
        w11, w12 = self.g['writes'][11], self.g['writes'][12]
        self.put(w11['cas'], w11['off'], self.g['regions'][11][1])
        r = self.install_text()
        self.assertEqual(self.state_of(12), 'post')
        self.assertEqual(r['text']['already'], 1)

    def test_unknown_requires_is_skipped(self):
        k = Krp(self.g['krp'])
        man = k.manifest
        man['writes'][5]['requires'] = ['BASE', 'NOPE']
        write_krp(self.g['krp'], man, [('T', k.segment_bytes(0))], preset=1)
        r = self.install_text()
        self.assertEqual(r['text']['unknown_bundles'], ['NOPE'])
        self.assertEqual(self.state_of(5), 'pre')
        self.assertEqual(r['text']['skipped'], {'requires': 1})

    def test_build_mismatch_unbundled(self):
        k = Krp(self.g['krp'])
        man = k.manifest
        man['writes'][4]['post'] = '0' * 64
        write_krp(self.g['krp'], man, [('T', k.segment_bytes(0))], preset=1)
        r = self.install_text()
        self.assertEqual(r['text']['build_mismatch'], 1)
        self.assertEqual(r['text']['skipped'], {'build': 1})
        self.assertEqual(self.state_of(4), 'pre')
        self.assertEqual(self.state_of(5), 'post')
        self.assertIn('조립 불일치 1곳', r['message']['text'])

    def test_build_mismatch_in_base(self):
        k = Krp(self.g['krp'])
        man = k.manifest
        man['writes'][0]['post'] = '0' * 64
        write_krp(self.g['krp'], man, [('T', k.segment_bytes(0))], preset=1)
        r = self.install_text()
        self.assertFalse(r['text']['base_ok'])
        for i in range(13):
            self.assertEqual(self.state_of(i), 'pre', i)
        self.assertEqual(r['message']['code'], 'base_failed')

    def test_stranded_after_update(self):
        """BASE member changed by an "update" after install: every other old Korean result goes back to the original
        (English instead of □), the changed member stays untouched, captions stay applied."""
        self.patcher().install()
        self.corrupt(1)
        changed = self.region(CAS_B, self.g['writes'][1]['off'], self.g['writes'][1]['len'])
        r = self.patcher().scan()
        self.assertFalse(r['text']['base_ok'])
        self.assertEqual(r['text']['stranded'], 12)
        self.assertEqual(r['text']['stranded_to_revert'], 12)
        r = self.patcher().install()
        self.assertEqual(r['text']['reverted_stranded'], 12)
        self.assertEqual(r['text']['stranded_kept'], 0)
        self.assertEqual(r['message']['code'], 'base_failed')
        self.assertIn('원본(영어)으로 되돌렸습니다', r['message']['text'])
        self.assertNotIn('□로 보일', r['message']['text'])
        for i in range(13):
            if i != 1:
                self.assertEqual(self.state_of(i), 'pre', i)
        self.assertEqual(self.region(CAS_B, self.g['writes'][1]['off'], self.g['writes'][1]['len']), changed)
        self.assertEqual(r['captions']['already'], 6)
        r2 = self.patcher().install()                     # nothing left to do
        self.assertEqual(r2['text']['reverted_stranded'], 0)
        self.assertEqual(r2['text']['stranded'], 0)

    def test_stranded_kairos_dependents_only(self):
        self.patcher().install(components=('text',))
        self.corrupt(8)
        r = self.patcher().install(components=('text',))
        self.assertEqual(r['text']['reverted_stranded'], 2)
        self.assertEqual((self.state_of(9), self.state_of(10)), ('pre', 'pre'))
        for i in (0, 1, 2, 3, 4, 5, 6, 7, 11, 12):
            self.assertEqual(self.state_of(i), 'post', i)

    def test_stranded_without_backup_is_kept_and_reported(self):
        self.patcher().install(components=('text',))
        bs = BlobStore(os.path.join(self.sr, 'backup'))
        idx = bs.index
        del idx['blobs'][self.g['writes'][9]['pre']]
        from krpatch.backup import _atomic_json
        _atomic_json(bs.index_path, idx)
        self.corrupt(8)
        r = self.patcher().install(components=('text',))
        self.assertEqual(r['text']['reverted_stranded'], 1)
        self.assertEqual(r['text']['stranded_kept'], 1)
        self.assertEqual((self.state_of(9), self.state_of(10)), ('post', 'pre'))
        self.assertIn('백업이 없어 되돌리지 못했습니다', r['message']['text'])

    def test_stranded_dry_run_changes_nothing(self):
        self.patcher().install(components=('text',))
        self.corrupt(8)
        before = {c: self.cas(c) for c in self.g['orig']}
        r = self.patcher().install(components=('text',), dry_run=True)
        self.assertEqual(r['text']['stranded_to_revert'], 2)
        self.assertIn('설치 때 원본(영어)으로 되돌립니다', r['message']['text'])
        for c, b in before.items():
            self.assertEqual(self.cas(c), b)

    def test_partial_applied_is_completed(self):
        w = self.g['writes'][2]
        self.put(w['cas'], w['off'], self.g['regions'][2][1])
        r = self.install_text()
        self.assertEqual((r['text']['applied'], r['text']['already']), (12, 1))
        self.assert_all('expect')


class TestFontInputs(GameCase):
    """builder.font_inputs(ctx, which) reads only fontchain.needed_inputs(which, recipe) (W3 request 3)."""
    def test_changed_kairos_input_does_not_break_base_fonts(self):
        from krpatch import builder
        ws = self.g['writes']

        def inp(i):
            w = ws[i]
            return dict(cas=w['cas'], off=w['off'], len=w['len'], osz=10 ** 6, sha=w['pre'])
        self.corrupt(8)                                       # the Kairos original is 'other' now
        fonts = dict(recipe={'body': {'tune_ref': 'ref', 'names_from': 'seolsansvar', 'latin': 'ref'},
                             'kairos': {'kind': 'kairos', 'base': 'kairos', 'seol': 'seolsansvar'}},
                     inputs={'seolsansvar': inp(0), 'ref': inp(4), 'kairos': inp(8)}, outputs={})
        ctx = builder.Ctx(self.gd, os.path.join(self.gd, 'oo2core_9_win64.dll'), [], os.path.join(self.root, 'w'), None,
                          fonts, {})
        got = builder.font_inputs(ctx, 'body')
        self.assertEqual(sorted(got), ['ref', 'seolsansvar'])
        with self.assertRaises(ValueError):
            builder.font_inputs(ctx, 'kairos')
        with self.assertRaises(ValueError):
            builder.font_inputs(ctx)                         # old behaviour: everything


# ====================================================================== relocation
class TestRelocation(GameCase):
    def shift_file(self, c, n, at=0):
        p = os.path.join(self.gd, *c.split('/'))
        b = rfile(p)
        pad = random.Random(n).randbytes(n)
        wfile(p, b[:at] + pad + b[at:])
        return b[:at] + pad + b[at:]

    def expected_shifted(self, c, n):
        """expected bytes of a file whose content was shifted by n at 0, after install."""
        b = bytearray(self.cas(c))
        for w in self.g['writes']:
            if w['cas'] == c:
                b[w['off'] + n:w['off'] + n + w['len']] = self.g['regions'][w['id']][1]
        return bytes(b)

    def test_same_shift_whole_file(self):
        before = self.shift_file(CAS_B, 4096)
        r = self.patcher().scan()
        self.assertEqual(r['text']['applied'], 13)
        self.assertEqual(r['text']['relocated'], 6)
        st = r['text']['scan_stats']
        self.assertGreaterEqual(st['search'], 1)                 # first one searched, the rest by the learned shift
        self.assertEqual(st['search'] + st['delta'], 6)
        exp = self.expected_shifted(CAS_B, 4096)
        r = self.patcher(wmx_engine=None).install(components=('text',))
        self.assertEqual(r['message']['code'], 'complete', r['message'])
        self.assertEqual(self.cas(CAS_B), exp)
        inst = statefile.load_installed(statefile.Paths(self.sr))
        self.assertEqual(len(inst['relocated']), 6)
        # re-install: recorded positions, no search
        r2 = self.patcher().install(components=('text',))
        self.assertEqual(r2['text']['already'], 13)
        self.assertEqual(r2['text']['scan_stats']['search'], 0)
        self.assertEqual(r2['text']['scan_stats']['recorded'], 6)
        # uninstall -> back to the shifted original
        self.patcher().uninstall(components=('text',))
        self.assertEqual(self.cas(CAS_B), before)

    def test_shift_without_state_file_is_found_by_search(self):
        self.shift_file(CAS_A, 1000)
        r = self.patcher().install(components=('text',))
        self.assertEqual(r['text']['applied'], 13)
        shutil.rmtree(os.path.join(self.sr, 'state'))
        r2 = self.patcher().scan(components=('text',))
        # these results keep the original's first 12 bytes, so the anchor search finds them as 'post' even without
        # the state file (a result that changes the first bytes would need the state file: see the development notes)
        self.assertEqual(r2['text']['already'], 13)
        self.assertGreater(sum(r2['text']['scan_stats'][k] for k in ('search', 'delta', 'recorded')), 0)

    def test_duplicates_in_same_cas_are_all_targets(self):
        w = self.g['writes'][4]
        orig = self.g['regions'][4][0]
        b = bytearray(self.cas(CAS_B))
        b[w['off'] + 50] ^= 1                    # nominal changed
        b += orig + b'x' * 77 + orig + b'y' * 10  # two copies at the end
        wfile(os.path.join(self.gd, *CAS_B.split('/')), bytes(b))
        n0 = len(b) - (2 * len(orig) + 87)
        r = self.patcher().install(components=('text',))
        self.assertEqual(r['text']['applied'], 13)
        new = self.g['regions'][4][1]
        cur = self.cas(CAS_B)
        self.assertEqual(cur[n0:n0 + len(orig)], new)
        self.assertEqual(cur[n0 + len(orig) + 77:n0 + 2 * len(orig) + 77], new)
        self.assertNotEqual(cur[w['off']:w['off'] + w['len']], new)
        inst = statefile.load_installed(statefile.Paths(self.sr))
        self.assertEqual(len(inst['relocated']['4']), 2)
        self.patcher().uninstall(components=('text',))
        self.assertEqual(self.cas(CAS_B), bytes(b))

    def test_other_cas_same_folder(self):
        w = self.g['writes'][5]
        orig = self.g['regions'][5][0]
        self.put(w['cas'], w['off'], b'\0' * w['len'])           # gone from its CAS ...
        c = os.path.join(self.gd, *CAS_C.split('/'))
        wfile(c, rfile(c) + orig + b'z' * 33)                    # ... and now in cas_03 of the same folder
        r = self.patcher().install(components=('text',))
        self.assertEqual(r['text']['applied'], 13)
        self.assertEqual(r['text']['scan_stats']['cross'], 1)
        cur = self.cas(CAS_C)
        self.assertEqual(cur[-(len(orig) + 33):-33], self.g['regions'][5][1])

    def test_other_cas_limit(self):
        w = self.g['writes'][5]
        self.put(w['cas'], w['off'], b'\0' * w['len'])
        r = self.patcher(cross_max=0).scan(components=('text',))
        self.assertEqual(r['text']['scan_stats']['cross'], 0)
        self.assertEqual(r['text']['skipped'], {'other': 1})

    def test_no_relocate_option(self):
        self.shift_file(CAS_B, 512)
        r = self.patcher(relocate=False).scan(components=('text',))
        self.assertFalse(r['text']['base_ok'])

    def test_overlap_conflict_drops_searched_copy(self):
        ws = self.g['writes']
        sc = textcore.TextScanner(self.gd, ws)
        st = {w['id']: textcore.WState(w['id']) for w in ws}
        w2, w3, w4 = ws[2], ws[3], ws[4]
        st[3].targets.append(textcore.Target(w3['cas'], w3['off'], w3['len'], 'pre', 'nominal'))
        st[2].targets.append(textcore.Target(w3['cas'], w3['off'] + 10, w2['len'], 'pre', 'search'))   # overlaps 3
        st[4].targets.append(textcore.Target(CAS_C, 0, w4['len'], 'pre', 'cross'))
        st[5].targets.append(textcore.Target(CAS_C, 5, ws[5]['len'], 'pre', 'cross'))                # equal rank: both go
        sc._resolve_conflicts(st)
        self.assertEqual(st[3].status, 'pre')
        self.assertEqual(st[2].status, 'other')
        self.assertEqual((st[4].status, st[5].status), ('other', 'other'))
        self.assertEqual(sc.stats['conflicts'], 3)

    def test_find_anchors_chunk_boundary(self):
        p = os.path.join(self.root, 'big.bin')
        a = b'ANCHOR-123456'
        data = bytearray(textcore.CHUNK + 100)
        pos = [5, textcore.CHUNK - 6, textcore.CHUNK + 50]
        for q in pos:
            data[q:q + len(a)] = a
        wfile(p, bytes(data))
        hits, complete = textcore.find_anchors(p, [a])
        self.assertTrue(complete)
        self.assertEqual(hits[a], pos)


# ====================================================================== uninstall rules
class TestUninstallRules(GameCase):
    def test_missing_backup_keeps_prerequisites(self):
        self.patcher().install(components=('text',))
        bs = BlobStore(os.path.join(self.sr, 'backup'))
        idx = bs.index
        del idx['blobs'][self.g['writes'][9]['pre']]            # MGSR dependent loses its original
        from krpatch.backup import _atomic_json
        _atomic_json(bs.index_path, idx)
        u = self.patcher().uninstall(components=('text',))
        self.assertEqual(u['message']['code'], 'partial')
        self.assertEqual(self.state_of(9), 'post')
        self.assertEqual(self.state_of(8), 'post')              # KAIROS stays (a dependent stays)
        self.assertEqual(self.state_of(0), 'post')              # BASE stays
        self.assertEqual(self.state_of(1), 'post')
        for i in (2, 3, 4, 5, 6, 7, 10, 11, 12):
            self.assertEqual(self.state_of(i), 'pre', i)
        self.assertTrue(BlobStore(os.path.join(self.sr, 'backup')).exists())   # kept: something is still ours

    def test_updated_location_not_touched(self):
        self.patcher().install(components=('text',))
        self.corrupt(4)                                           # changed by a game update after install
        changed = self.region(CAS_B, self.g['writes'][4]['off'], self.g['writes'][4]['len'])
        self.patcher().uninstall(components=('text',))
        self.assertEqual(self.region(CAS_B, self.g['writes'][4]['off'], self.g['writes'][4]['len']), changed)
        self.assertEqual(self.state_of(5), 'pre')

    def test_uninstall_order(self):
        self.patcher().install(components=('text',))
        tags = []
        orig_begin = Journal.begin

        def spy(self_, tag):
            tags.append(tag)
            return orig_begin(self_, tag)
        with mock.patch.object(Journal, 'begin', spy):
            self.patcher().uninstall(components=('text',))
        self.assertEqual(tags[-1], 'bundle:BASE')
        self.assertLess(tags.index('bundle:KAIROS'), tags.index('bundle:BASE'))
        mg = [i for i, t in enumerate(tags) if t.startswith('batch:r2')]
        self.assertTrue(mg and mg[0] < tags.index('bundle:KAIROS'))

    def test_install_order(self):
        tags = []
        orig_begin = Journal.begin

        def spy(self_, tag):
            tags.append(tag)
            return orig_begin(self_, tag)
        with mock.patch.object(Journal, 'begin', spy):
            self.patcher().install()
        self.assertEqual(tags[0], 'bundle:BASE')
        self.assertEqual(tags[-1], 'captions:apply')
        k = tags.index('bundle:KAIROS')
        self.assertTrue(all(tags.index(t) < k for t in tags if t.startswith('batch:r1')))
        self.assertTrue(all(tags.index(t) > k for t in tags if t.startswith('batch:r2')))


# ====================================================================== W2's real engine (small real-format .wmx)
WMX_DIR = os.path.join(DIST2, 'wmx')


def write_real_wmx(path, game_dir, cap):
    """tiny captions.wmx in W2's WMX1 format from the test caption rows (cap: k -> (cas, off, orig, new))."""
    sys.path.insert(0, WMX_DIR)
    import wmxformat as F
    from compression import zstd
    rels = sorted({c for c, off, o, n in cap.values()})
    rows = sorted(((rels.index(c), off, o, n) for c, off, o, n in cap.values()))
    table = bytearray()
    body = bytearray()
    for ci, off, o, n in rows:
        table += F.pack_row(ci, off, len(o), hashlib.sha256(o).digest()[:16], hashlib.sha256(n).digest()[:16], o[:12])
        body += bytes(a ^ b for a, b in zip(o, n))
    c = zstd.compress(bytes(body))
    meta = dict(format='WMX1', rows=len(rows), cas=rels, table_sha256=hashlib.sha256(table).hexdigest(),
                chunks=[[0, len(rows), len(body), 0, len(c)]], target_build='27207998', game_version=GV)
    mj = json.dumps(meta).encode()
    import struct
    with open(path, 'wb') as f:
        f.write(F.MAGIC + struct.pack('<I', len(mj)) + mj + bytes(table) + c)


@unittest.skipUnless(os.path.exists(os.path.join(WMX_DIR, 'wmxengine.py')), "W2's wmxengine not present")
class TestRealWmxEngine(GameCase):
    def setUp(self):
        super().setUp()
        write_real_wmx(self.g['wmx'], self.gd, self.g['cap'])

    def real(self, **kw):
        return Patcher(data_dir=self.g['data'], game_dir=self.gd, state_root=self.sr, jobs=1, allow_running=True, **kw)

    def test_engine_loads_and_cas_list(self):
        p = self.real()
        self.assertIsNotNone(p.wmx_engine())
        self.assertEqual(sorted(p.caption_cas()), sorted([CAS_A, CAS_C]))

    def test_install_reinstall_uninstall_with_real_engine(self):
        r = self.real().install()
        self.assertEqual(r['captions']['applied'], 6, r['captions'])
        self.assertEqual(r['message']['code'], 'complete', r['message'])
        self.assert_all('expect')
        self.assertFalse(os.path.exists(os.path.join(self.sr, 'state', 'journal.bin')))
        r2 = self.real().install()
        self.assertEqual(r2['action'], 'already')
        self.assertEqual(r2['captions']['applied'], 0)
        self.assertEqual(r2['captions']['already'], 6)
        u = self.real().uninstall()
        self.assertEqual(u['captions']['reverted'], 6, u['captions'])
        self.assertEqual(u['message']['code'], 'complete', u['message'])
        self.assert_all('orig')
        self.assertFalse(os.path.exists(os.path.join(self.sr, 'state', 'journal.bin')))

    def test_relocated_caption_rows(self):
        # shift cas_03 (captions only file) by 4096 bytes: W2's engine follows it
        c = os.path.join(self.gd, *CAS_C.split('/'))
        pad = random.Random(5).randbytes(4096)
        wfile(c, pad + rfile(c))
        r = self.real().install(components=('captions',))
        self.assertEqual(r['captions']['applied'], 6, r['captions'])
        self.assertEqual(r['captions']['relocated'], 4)
        self.assertEqual(rfile(c), pad + self.g['expect'][CAS_C])


def write_real_wmx2(path, g, masked=(0, 4), ms=100, ml=80):
    """WMX2 (W2 판 2) with masked rows: for the rows in `masked` the result gets a zero run [ms, ms+ml) and the XOR
    there is 0 (the original is not in the file). Updates g['cap'] / g['expect'] to the new results."""
    sys.path.insert(0, WMX_DIR)
    import wmxformat as F
    from compression import zstd
    import struct
    for k in masked:
        c, off, o, nw = g['cap'][k]
        nw = nw[:ms] + bytes(ml) + nw[ms + ml:]
        g['cap'][k] = (c, off, o, nw)
        e = bytearray(g['expect'][c])
        e[off:off + len(nw)] = nw
        g['expect'][c] = bytes(e)
    rels = sorted({c for c, off, o, n in g['cap'].values()})
    rows = sorted((rels.index(c), off, k) for k, (c, off, o, n) in g['cap'].items())
    table, body, masks = bytearray(), bytearray(), {}
    for ri, (ci, off, k) in enumerate(rows):
        c, off, o, n = g['cap'][k]
        x = bytearray(a ^ b for a, b in zip(o, n))
        flags = 0
        if k in masked:
            x[ms:ms + ml] = bytes(ml)
            masks[str(ri)] = [[ms, ml]]
            flags = F.FLAG_MASKED
        table += F.pack_row(ci, off, len(o), hashlib.sha256(o).digest()[:16], hashlib.sha256(n).digest()[:16], o[:12],
                            flags)
        body += x
    cz = zstd.compress(bytes(body))
    meta = dict(format='WMX2', rows=len(rows), cas=rels, table_sha256=hashlib.sha256(table).hexdigest(),
                chunks=[[0, len(rows), len(body), 0, len(cz)]], masks=masks, target_build='27207998', game_version=GV)
    mj = json.dumps(meta).encode()
    with open(path, 'wb') as f:
        f.write(b'WMX2' + struct.pack('<I', len(mj)) + mj + bytes(table) + cz)


@unittest.skipUnless(os.path.exists(os.path.join(WMX_DIR, 'wmxengine.py')), "W2's wmxengine not present")
class TestRealWmx2Masked(GameCase):
    def setUp(self):
        super().setUp()
        write_real_wmx2(self.g['wmx'], self.g)
        self.bak = os.path.join(self.sr, 'backup', 'captions_masked.wmxbak')

    def real(self, **kw):
        return Patcher(data_dir=self.g['data'], game_dir=self.gd, state_root=self.sr, jobs=1, allow_running=True, **kw)

    def cap_state(self, k):
        c, off, o, n = self.g['cap'][k]
        b = self.region(c, off, len(o))
        return 'post' if b == n else 'pre' if b == o else 'other'

    def test_masked_rows_install_reinstall_uninstall(self):
        r = self.real().install()
        self.assertEqual(r['captions']['applied'], 6, r['captions'])
        self.assertEqual((r['captions']['masked_written'], r['captions']['masked_no_backup']), (2, 0))
        self.assertTrue(os.path.exists(self.bak))
        self.assertEqual(r['message']['code'], 'complete', r['message'])
        self.assert_all('expect')
        r2 = self.real().install()
        self.assertEqual((r2['captions']['applied'], r2['captions']['already']), (0, 6))
        self.assertTrue(os.path.exists(self.bak))
        u = self.real().uninstall()
        self.assertEqual(u['captions']['reverted'], 6, u['captions'])
        self.assertEqual(u['captions']['masked_written'], 2)
        self.assertEqual(u['message']['code'], 'complete', u['message'])
        self.assert_all('orig')
        self.assertFalse(os.path.exists(self.bak))                 # cleaned after a complete uninstall

    def test_keep_backup_keeps_masked_backup(self):
        self.real().install()
        self.real().uninstall(keep_backup=True)
        self.assert_all('orig')
        self.assertTrue(os.path.exists(self.bak))

    def test_backup_file_lost_before_uninstall(self):
        self.real().install()
        os.remove(self.bak)
        u = self.real().uninstall()
        self.assertEqual(u['captions']['masked_no_backup'], 2)
        self.assertEqual(u['message']['code'], 'partial')
        self.assertIn('captions_masked.wmxbak', u['message']['text'])
        self.assertEqual((self.cap_state(0), self.cap_state(4)), ('post', 'post'))   # left as result
        for k in (1, 2, 3, 5):
            self.assertEqual(self.cap_state(k), 'pre', k)
        for w in self.g['writes']:
            self.assertEqual(self.state_of(w['id']), 'pre')
        st = statefile.load_installed(statefile.Paths(self.sr))
        self.assertTrue(st['components']['captions']['installed'])
        # backup gone for good: a later full uninstall cannot do better, but nothing breaks
        u2 = self.real().uninstall()
        self.assertEqual(u2['captions']['masked_no_backup'], 2)

    def test_engine_without_backup_path_skips_masked_rows(self):
        import types
        sys.path.insert(0, WMX_DIR)
        real = krpatch.load_wmx_engine()

        def apply(game_dir, wmx_path, scan_result, journal, progress=None, cancel=None):
            return real.apply(game_dir, wmx_path, scan_result, journal, progress=progress, cancel=cancel)
        eng = types.SimpleNamespace(scan=real.scan, apply=apply, revert=real.revert, WmxFile=real.WmxFile)
        r = self.real(wmx_engine=eng).install(components=('captions',))
        self.assertEqual(r['captions']['masked_no_backup'], 2)
        self.assertEqual(r['captions']['applied'], 4)
        self.assertIn('되돌리기용 백업을 남길 수 없어', r['message']['text'])
        self.assertEqual((self.cap_state(0), self.cap_state(4)), ('pre', 'pre'))
        self.assertFalse(os.path.exists(self.bak))
        r2 = self.real().install(components=('captions',))       # normal engine: the 2 rows now get written
        self.assertEqual((r2['captions']['applied'], r2['captions']['masked_written']), (2, 2))
        for k in range(6):
            self.assertEqual(self.cap_state(k), 'post', k)


# ====================================================================== journal
class TestJournal(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix='krp2_j_')
        self.gd = os.path.join(self.root, 'game')
        self.f = os.path.join(self.gd, 'a.cas')
        wfile(self.f, bytes(range(256)) * 64)

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def test_recover_restores_and_clears(self):
        j = Journal(os.path.join(self.root, 'st'), self.gd)
        j.begin('t')
        orig = rfile(self.f)
        j.record(self.f, 10, orig[10:110], after=b'\xAA' * 100)
        j.record(self.f, 1000, orig[1000:1300], after=b'\xBB' * 300)
        j.sync()
        with open(self.f, 'r+b') as f:
            f.seek(10)
            f.write(b'\xAA' * 100)
            f.seek(1000)
            f.write(b'\xBB' * 300)
        j.abort_close()                                   # "crash"
        j2 = Journal(os.path.join(self.root, 'st'), self.gd)
        self.assertEqual(j2.pending()['records'], 2)
        r = j2.recover(self.gd)
        self.assertEqual(r['restored'], 2)
        self.assertEqual(rfile(self.f), orig)
        self.assertIsNone(j2.pending())
        self.assertIsNone(j2.recover(self.gd))

    def test_torn_tail_ignored_and_relative_path(self):
        st = os.path.join(self.root, 'st')
        j = Journal(st, self.gd)
        j.begin('t')
        orig = rfile(self.f)
        j.record(self.f, 0, orig[:50], after=b'\0' * 50)
        j.abort_close()
        with open(os.path.join(st, 'journal.bin'), 'ab') as f:
            f.write(b'R\x10\x00\x00\x00{"p":')                 # torn record
        with open(self.f, 'r+b') as f:
            f.write(b'\0' * 50)
        moved = os.path.join(self.root, 'moved_game')           # game folder moved: relative path is used
        shutil.move(self.gd, moved)
        r = Journal(st).recover(moved)
        self.assertTrue(r['torn'])
        self.assertEqual(rfile(os.path.join(moved, 'a.cas')), orig)

    def test_commit_clears_and_begin_refuses_pending(self):
        st = os.path.join(self.root, 'st')
        j = Journal(st, self.gd)
        j.begin('a')
        j.record(self.f, 0, b'x')
        j.commit()
        self.assertIsNone(j.pending())
        j.begin('b')
        j.record(self.f, 0, b'y')
        j.abort_close()
        from krpatch.journal import JournalError
        with self.assertRaises(JournalError):
            Journal(st, self.gd).begin('c')


class TestCrashRecovery(GameCase):
    captions = False

    def run_cli(self, cmd, crash=None):
        env = dict(os.environ, PYTHONIOENCODING='utf-8')
        env.pop('KRPATCH_TEST_CRASH_AFTER', None)
        if crash is not None:
            env['KRPATCH_TEST_CRASH_AFTER'] = str(crash)
        return subprocess.run([sys.executable, '-m', 'krpatch', cmd, '--data', self.g['data'], '--game-dir', self.gd,
                               '--state-root', self.sr, '-j', '1', '--text-only', '--allow-running'],
                              cwd=DIST2, env=env, capture_output=True, timeout=300)

    def out(self, r):
        return r.stdout.decode('utf-8', 'replace') + r.stderr.decode('utf-8', 'replace')

    def test_kill_mid_install_then_install(self):
        r = self.run_cli('install', crash=4)
        self.assertEqual(r.returncode, 97, self.out(r))
        self.assertTrue(os.path.exists(os.path.join(self.sr, 'state', 'journal.bin')))
        p = self.patcher()
        self.assertIsNotNone(p.status()['journal'])
        r = self.run_cli('install')
        self.assertEqual(r.returncode, 0, self.out(r))
        self.assertIn('원래대로 돌려놓았습니다', self.out(r))
        for i in range(13):
            self.assertEqual(self.state_of(i), 'post', i)
        self.assertFalse(os.path.exists(os.path.join(self.sr, 'state', 'journal.bin')))

    def test_kill_mid_install_then_uninstall(self):
        r = self.run_cli('install', crash=6)
        self.assertEqual(r.returncode, 97, self.out(r))
        r = self.run_cli('uninstall')
        self.assertEqual(r.returncode, 0, self.out(r))
        for c in (CAS_A, CAS_B, CAS_O):
            self.assertEqual(self.cas(c), self.g['orig'][c])

    def test_kill_mid_uninstall(self):
        self.assertEqual(self.run_cli('install').returncode, 0)
        r = self.run_cli('uninstall', crash=5)
        self.assertEqual(r.returncode, 97, self.out(r))
        r = self.run_cli('uninstall')
        self.assertEqual(r.returncode, 0, self.out(r))
        for c in (CAS_A, CAS_B, CAS_O):
            self.assertEqual(self.cas(c), self.g['orig'][c])


# ====================================================================== cancel
class TestCancel(GameCase):
    def test_cancel_before_writing_changes_nothing(self):
        ev = __import__('threading').Event()
        ev.set()
        with self.assertRaises(krpatch.PatchCancelled):
            self.patcher(cancel=ev).install()
        self.assert_all('orig')

    def test_cancel_during_captions_then_reinstall(self):
        ev = __import__('threading').Event()

        def prog(stage, done, total):
            if stage == 'captions':
                ev.set()
        p = Patcher(data_dir=self.g['data'], game_dir=self.gd, state_root=self.sr, jobs=1, allow_running=True,
                    wmx_engine=fake_wmxengine, cancel=ev, on_progress=prog)
        with self.assertRaises(krpatch.PatchCancelled) as cm:
            p.install()
        self.assertIsNotNone(cm.exception.result)
        st = statefile.load_installed(statefile.Paths(self.sr))
        self.assertEqual(st['status'], 'partial')
        for i in range(13):
            self.assertEqual(self.state_of(i), 'post', i)          # text finished before the captions
        self.assertFalse(os.path.exists(os.path.join(self.sr, 'state', 'journal.bin')))
        r = self.patcher().install()
        self.assertEqual(r['captions']['applied'], 4)               # 2 of 6 were written before the cancel
        self.assert_all('expect')


# ====================================================================== checks & messages
class TestChecks(GameCase):
    def test_running_game_blocks_ea_does_not(self):
        p = Patcher(data_dir=self.g['data'], game_dir=self.gd, state_root=self.sr, wmx_engine=fake_wmxengine)
        with mock.patch('krpatch.sysinfo.process_names', return_value={'madden27.exe', 'eadesktop.exe'}):
            probs = p.check()
        self.assertTrue(any(x.code == 'running' and x.level == 'error' for x in probs))
        with mock.patch('krpatch.sysinfo.process_names', return_value={'eadesktop.exe', 'eabackgroundservice.exe'}):
            probs = p.check()
        self.assertFalse(any(x.level == 'error' for x in probs), probs)
        with mock.patch('krpatch.sysinfo.process_names', return_value={'madden27.exe'}):
            with self.assertRaises(PatchError):
                p.install()
        self.assert_all('orig')

    @unittest.skipUnless(sys.platform == 'win32', 'windows share modes')
    def test_locked_cas_blocks(self):
        import ctypes
        from ctypes import wintypes
        k32 = ctypes.windll.kernel32
        k32.CreateFileW.restype = wintypes.HANDLE
        k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD,
                                    wintypes.DWORD, wintypes.HANDLE]
        h = k32.CreateFileW(os.path.join(self.gd, *CAS_B.split('/')), 0x80000000, 1, None, 3, 0x80, None)  # read, share read
        try:
            probs = self.patcher().check()
            self.assertTrue(any(x.code == 'locked' for x in probs), probs)
        finally:
            k32.CloseHandle(h)

    def test_not_a_game_folder(self):
        p = Patcher(data_dir=self.g['data'], game_dir=self.root, state_root=self.sr)
        self.assertEqual(p.check()[0].code, 'no_game')
        with self.assertRaises(PatchError):
            p.install()


class TestVersionMessages(unittest.TestCase):
    def test_version_diff_message(self):
        root = tempfile.mkdtemp(prefix='krp2_v_')
        try:
            g = make_game(root, game_version='1.0.141.49588')
            w = g['writes'][3]
            p = os.path.join(g['gd'], *w['cas'].split('/'))
            with open(p, 'r+b') as f:
                f.seek(w['off'] + 5)
                f.write(b'\xFF\xFE')
            pt = Patcher(data_dir=g['data'], game_dir=g['gd'], state_root=os.path.join(root, 'u'), jobs=1,
                         allow_running=True, wmx_engine=fake_wmxengine)
            self.assertTrue(any(x.code == 'version' for x in pt.check()))
            r = pt.install()
            self.assertIs(r['version_match'], False)
            self.assertEqual(r['message']['code'], 'version_diff')
            self.assertIn('맞는 곳 18곳만 적용했습니다(건너뜀 1)', r['message']['text'])
        finally:
            shutil.rmtree(root, ignore_errors=True)

    def test_judge_table(self):
        j = report.judge
        self.assertEqual(j(dict(text=dict(selected=True, applied=3, already=1, skipped_total=0, base_ok=True)))['code'], 'complete')
        self.assertEqual(j(dict(version_match=None, text=dict(selected=True, applied=3, skipped_total=2, base_ok=True)))['code'],
                         'partial')
        r = j(dict(text=dict(selected=True, applied=0, skipped_total=9, base_ok=False),
                   captions=dict(selected=True, applied=0, already=0, skipped=0)))
        self.assertEqual(r['code'], 'base_failed')
        self.assertNotIn('자막은 적용', r['text'])


class TestGameDir(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix='krp2_gd_')

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def mkgame(self, d, ver='1.0.141.59947'):
        wfile(os.path.join(d, 'Madden27.exe'), b'MZ')
        os.makedirs(os.path.join(d, 'Data', 'Win32', 'superbundlelayout'), exist_ok=True)
        wfile(os.path.join(d, '__Installer', 'installerdata.xml'), ('<x><gameVersion version="%s" /></x>' % ver).encode())
        wfile(os.path.join(d, 'EAStore.ini'), b'[General]\nStoreName=Epic\n')

    def test_folder_checks_and_version(self):
        d = os.path.join(self.root, 'G')
        self.assertFalse(gamedir.is_game_dir(d))
        self.mkgame(d)
        self.assertTrue(gamedir.is_game_dir(d))
        g = gamedir.info_for_dir(d)
        self.assertEqual((g.game_version, g.store, g.source, g.valid), ('1.0.141.59947', 'Epic', 'game-dir', True))
        self.assertIsNone(g.fully_installed)

    def test_steam_manifest_next_to_folder(self):
        d = os.path.join(self.root, 'steamapps', 'common', 'Madden NFL 27')
        self.mkgame(d)
        wfile(os.path.join(self.root, 'steamapps', 'appmanifest_3940610.acf'),
              b'"AppState"\n{\n "appid" "3940610"\n "StateFlags" "6"\n "installdir" "Madden NFL 27"\n "buildid" "27207998"\n}')
        g = gamedir.info_for_dir(d)
        self.assertEqual((g.source, g.buildid, g.fully_installed), ('steam', '27207998', False))

    def test_epic_manifests(self):
        pd = os.path.join(self.root, 'PD')
        d = os.path.join(self.root, 'Epic Games', 'MaddenNFL27')
        self.mkgame(d)
        wfile(os.path.join(pd, 'Epic', 'EpicGamesLauncher', 'Data', 'Manifests', 'X.item'),
              json.dumps({'InstallLocation': d, 'AppName': 'x'}).encode())
        wfile(os.path.join(pd, 'Epic', 'EpicGamesLauncher', 'Data', 'Manifests', 'Y.item'),
              json.dumps({'InstallLocation': os.path.join(self.root, 'other')}).encode())
        c = gamedir.epic_candidates(pd)
        self.assertEqual([x.game_dir for x in c], [os.path.normpath(d)])
        self.assertEqual(c[0].source, 'epic')

    def test_ea_registry_and_order(self):
        d = os.path.join(self.root, 'EA', 'Madden NFL 27')
        self.mkgame(d)
        with mock.patch.object(gamedir, 'steam_candidates', return_value=[]), \
             mock.patch.object(gamedir, '_reg_value', return_value=d), \
             mock.patch.object(gamedir, 'epic_candidates', return_value=[gamedir.GameInfo(d, 'epic')]):
            gs = gamedir.find_games()
            self.assertEqual(len(gs), 1)                   # same folder from EA and Epic -> once, EA first
            self.assertEqual(gs[0].source, 'ea')
            self.assertEqual(gamedir.locate().game_dir, os.path.normpath(d))
        with mock.patch.object(gamedir, 'find_games', return_value=[]):
            self.assertIsNone(gamedir.locate())


if __name__ == '__main__':
    unittest.main()
