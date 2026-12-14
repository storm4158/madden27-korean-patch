"""Patcher: status / install / uninstall / crash recovery. No UI code here: callers pass callbacks.

    p = Patcher(krp_path, game_dir=None, backup_dir=None, jobs=None, on_progress=cb, on_log=log)
    st = p.status()          # read-only
    res = p.install()        # or p.install(dry_run=True)
    res = p.uninstall()

on_progress(stage, done, total)  stage in STAGES; on_log(text) gets Korean one-line messages.
Every failure raises PatchError(korean_message) - nothing is written to the game before all checks have passed."""
import hashlib
import os
import shutil
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from . import builder, steam, sysinfo
from .backup import BackupStore, Journal, BackupError, _atomic_json
from .krpfile import Krp, KrpError

sha256 = lambda b: hashlib.sha256(b).hexdigest()

STAGES = {'scan': '상태 확인', 'extract': '패치 데이터 풀기', 'build': '한글 데이터 만들기', 'verify': '결과 확인',
          'backup': '원본 백업', 'write': '게임 파일 쓰기', 'check': '쓴 결과 다시 확인', 'restore': '원본 되돌리기'}
GAME_PROCS = ('madden27.exe',)
EA_PROCS = ('eadesktop.exe', 'ealauncher.exe', 'origin.exe')   # EABackgroundService.exe is an always-on Windows service: not blocking
INTEGRITY = ('Steam에서 [라이브러리 > Madden NFL 27 > 속성 > 설치된 파일 > 게임 파일 무결성 확인]을 실행하면 '
             '게임 파일이 원래대로 복구됩니다.')


class PatchError(Exception):
    pass


class Problem:
    def __init__(self, level, code, text):
        self.level, self.code, self.text = level, code, text

    def __repr__(self):
        return '[%s] %s' % (self.level, self.text)


def _test_crash_after():
    v = os.environ.get('KRPATCH_TEST_CRASH_AFTER')
    return int(v) if v else None


class Patcher:
    def __init__(self, krp_path, game_dir=None, backup_dir=None, work_dir=None, jobs=None, on_progress=None,
                 on_log=None, allow_running=False, cancel=None):
        try:
            self.krp = Krp(krp_path)
            self.m = self.krp.manifest
        except (KrpError, OSError, ValueError) as ex:
            raise PatchError('패치 파일을 읽을 수 없습니다: %s' % ex)
        self.writes = self.m['writes']
        self.byid = {w['id']: w for w in self.writes}
        self.appid = int(self.m['appid'])
        self.buildid = str(self.m['buildid'])
        self._game_dir_arg = game_dir
        self.jobs = jobs or os.cpu_count() or 4
        self.on_progress = on_progress or (lambda stage, done, total: None)
        self.on_log = on_log or (lambda text: None)
        self.allow_running = allow_running
        self.cancel = cancel or threading.Event()
        self.game = None
        self.backup_dir = backup_dir or self.default_backup_dir()
        self.work_dir = work_dir or os.path.join(self.backup_dir, 'work')
        self.store = BackupStore(self.backup_dir)
        self.journal = Journal(self.backup_dir)
        self._lock = None

    # ------------------------------------------------------------------ basics
    def default_backup_dir(self):
        base = os.environ.get('LOCALAPPDATA') or os.path.expanduser('~')
        return os.path.join(base, 'MaddenKR', 'backup_%s' % self.buildid)

    def log(self, text):
        self.on_log(text)

    def info(self):
        m = self.m
        return dict(patch=m['patch_version'], buildid=self.buildid, appid=self.appid, writes=len(self.writes),
                    cas=len(m['cas']), bytes=sum(w['len'] for w in self.writes), plans=[p['name'] for p in m['plans']])

    def locate(self):
        if self.game is None:
            if self._game_dir_arg:
                self.game = steam.info_for_dir(self._game_dir_arg, self.appid)
            else:
                g = steam.find_game(self.appid)
                if g is None:
                    raise PatchError('Steam에서 Madden NFL 27 설치를 찾지 못했습니다. --game-dir 로 게임 폴더를 지정하세요.')
                self.game = g
        return self.game

    def cas_path(self, rel):
        return os.path.join(self.locate().game_dir, *rel.split('/'))

    def _acquire_lock(self):
        if self._lock:
            return
        os.makedirs(self.backup_dir, exist_ok=True)
        f = open(os.path.join(self.backup_dir, 'lock'), 'a+')
        try:
            import msvcrt
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        except ImportError:
            pass
        except OSError:
            f.close()
            raise PatchError('다른 한글패치 설치 프로그램이 이미 실행 중입니다.')
        self._lock = f

    def close(self):
        if self._lock:
            try:
                self._lock.close()
            except OSError:
                pass
            self._lock = None

    # ------------------------------------------------------------------ checks
    def check(self, write=True, need_oodle=True):
        """-> [Problem]; level 'error' blocks install/uninstall."""
        P = []
        g = self.locate()
        if not os.path.isdir(g.game_dir):
            P.append(Problem('error', 'no_game', '게임 폴더가 없습니다: %s' % g.game_dir))
            return P
        if g.acf:
            if str(g.buildid) != self.buildid:
                P.append(Problem('error', 'build', '게임 판이 다릅니다(설치된 판 %s, 이 패치는 %s 전용). 새 판용 패치를 기다려 주세요.'
                                 % (g.buildid, self.buildid)))
            if not g.fully_installed:
                P.append(Problem('error', 'state', 'Steam에서 게임이 완전히 설치된 상태가 아닙니다(업데이트·확인 중일 수 있음, StateFlags=%s).'
                                 % g.state_flags))
        else:
            P.append(Problem('warn', 'no_acf', 'Steam 앱 정보(appmanifest_%d.acf)를 찾지 못해 게임 판을 확인하지 못했습니다. '
                                               '파일 해시로만 확인합니다.' % self.appid))
        missing = []
        badsize = []
        for c in self.m['cas']:
            p = self.cas_path(c['path'])
            if not os.path.exists(p):
                missing.append(c['path'])
            elif os.path.getsize(p) != c['size']:
                badsize.append(c['path'])
        if missing:
            P.append(Problem('error', 'cas_missing', '게임 데이터 파일 %d개가 없습니다(예: %s).' % (len(missing), missing[0])))
        if badsize:
            P.append(Problem('error', 'cas_size', '게임 데이터 파일 %d개의 크기가 다릅니다(다른 판이거나 손상, 예: %s). %s'
                             % (len(badsize), badsize[0], INTEGRITY)))
        if need_oodle:
            dll = os.path.join(g.game_dir, self.m['oodle']['file'])
            if not os.path.exists(dll):
                P.append(Problem('error', 'oodle', '게임 폴더에 %s 이(가) 없습니다.' % self.m['oodle']['file']))
            else:
                with open(dll, 'rb') as f:
                    h = sha256(f.read())
                if h != self.m['oodle']['sha256']:
                    P.append(Problem('error', 'oodle', '%s 해시가 다릅니다(다른 판). 이 패치로 설치할 수 없습니다.' % self.m['oodle']['file']))
        if write:
            procs = sysinfo.process_names()
            run_game = [p for p in GAME_PROCS if p in procs]
            run_ea = [p for p in EA_PROCS if p in procs]
            if run_game:
                P.append(Problem('warn' if self.allow_running else 'error', 'running', '게임이 실행 중입니다. 게임을 끄고 다시 시도하세요.'))
            if run_ea:
                P.append(Problem('warn' if self.allow_running else 'error', 'ea_running',
                                 'EA app이 실행 중입니다(%s). EA app을 완전히 종료(트레이 아이콘 포함)한 뒤 다시 시도하세요.' % ', '.join(run_ea)))
            if sysinfo.under_program_files(g.game_dir) and not sysinfo.is_admin():
                P.append(Problem('error', 'admin', '게임이 Program Files 아래에 있어 관리자 권한이 필요합니다. 관리자 권한으로 다시 실행하세요.'))
        return P

    def _raise_errors(self, problems):
        errs = [p for p in problems if p.level == 'error']
        for p in problems:
            if p.level == 'warn':
                self.log('주의: ' + p.text)
        if errs:
            raise PatchError('\n'.join(p.text for p in errs))

    # ------------------------------------------------------------------ region state
    def scan(self, ids=None, stage='scan'):
        """-> {id: 'original' | 'installed' | 'unknown'} (reads every region once, grouped by file)"""
        recs = [self.byid[i] for i in ids] if ids is not None else self.writes
        bycas = {}
        for r in recs:
            bycas.setdefault(r['cas'], []).append(r)
        out = {}
        n = 0
        total = len(recs)
        for cas, rs in sorted(bycas.items()):
            p = self.cas_path(cas)
            try:
                f = open(p, 'rb')
            except OSError:
                for r in rs:
                    out[r['id']] = 'unknown'
                n += len(rs)
                continue
            with f:
                for r in sorted(rs, key=lambda r: r['off']):
                    f.seek(r['off'])
                    h = sha256(f.read(r['len']))
                    out[r['id']] = 'installed' if h == r['post'] else 'original' if h == r['pre'] else 'unknown'
                    n += 1
                    if n % 200 == 0 or n == total:
                        self.on_progress(stage, n, total)
        return out

    @staticmethod
    def summarize(states):
        c = {'original': 0, 'installed': 0, 'unknown': 0}
        for v in states.values():
            c[v] += 1
        if c['unknown']:
            overall = 'unknown'
        elif c['installed'] == len(states):
            overall = 'installed'
        elif c['original'] == len(states):
            overall = 'original'
        else:
            overall = 'partial'
        return overall, c

    def status(self):
        """read-only report (dict)."""
        g = self.locate()
        problems = self.check(write=True)
        rep = dict(info=self.info(), game_dir=g.game_dir, acf=g.acf, game_buildid=g.buildid, state_flags=g.state_flags,
                   backup_dir=self.backup_dir, problems=problems, journal=self.journal.load(),
                   backup=len(self.store.index['regions']) if self.store.exists() else 0)
        if any(p.code in ('no_game', 'cas_missing', 'cas_size') for p in problems):
            rep.update(overall='unavailable', counts={})
            return rep
        states = self.scan()
        overall, counts = self.summarize(states)
        if rep['journal']:
            overall = 'interrupted'
        rep.update(overall=overall, counts=counts, states=states)
        return rep

    # ------------------------------------------------------------------ writing
    def _write_regions(self, items, label):
        """items: [(rec, provider())] ; groups by file, fsync per file. Test hook: KRPATCH_TEST_CRASH_AFTER=N."""
        crash = _test_crash_after()
        delay = float(os.environ.get('KRPATCH_TEST_WRITE_DELAY') or 0)
        bycas = {}
        for rec, prov in items:
            bycas.setdefault(rec['cas'], []).append((rec, prov))
        n = 0
        total = len(items)
        for cas, lst in sorted(bycas.items()):
            with open(self.cas_path(cas), 'r+b') as f:
                for rec, prov in sorted(lst, key=lambda x: x[0]['off']):
                    data = prov()
                    if len(data) != rec['len']:
                        raise PatchError('내부 오류: 쓸 데이터 길이가 다릅니다(%d)' % rec['id'])
                    f.seek(rec['off'])
                    if crash is not None and n >= crash:
                        f.write(data[:len(data) // 2])
                        f.flush()
                        os.fsync(f.fileno())
                        os._exit(97)
                    f.write(data)
                    n += 1
                    self.journal.note('%s %d' % (label, rec['id']))
                    if delay:
                        self.journal.flush()
                        time.sleep(delay)
                    if n % 50 == 0 or n == total:
                        self.on_progress('write' if label == 'w' else 'restore', n, total)
                f.flush()
                os.fsync(f.fileno())
        return n

    def _stream_provider(self, wid):
        p = os.path.join(self.work_dir, 'streams', '%05d.bin' % wid)

        def prov():
            with open(p, 'rb') as f:
                return f.read()
        return prov

    def _backup_provider(self, wid):
        rec = self.byid[wid]
        return lambda: self.store.read(wid, rec['pre'])

    def _verify_streams(self, ids):
        bad = []
        for i, wid in enumerate(ids):
            p = os.path.join(self.work_dir, 'streams', '%05d.bin' % wid)
            try:
                with open(p, 'rb') as f:
                    b = f.read()
            except OSError:
                bad.append(wid)
                continue
            if len(b) != self.byid[wid]['len'] or sha256(b) != self.byid[wid]['post']:
                bad.append(wid)
            if (i + 1) % 200 == 0 or i + 1 == len(ids):
                self.on_progress('verify', i + 1, len(ids))
        return bad

    def _restore(self, ids, label='복구'):
        """write originals from the backup for ids (journal must already be open). -> count"""
        missing = [i for i in ids if not self.store.has(i, self.byid[i]['pre'])]
        if missing:
            raise PatchError('백업에 원본이 없는 구역이 %d곳 있어 되돌릴 수 없습니다. %s' % (len(missing), INTEGRITY))
        bad = self.store.verify([(i, self.byid[i]['pre']) for i in ids])
        if bad:
            raise PatchError('백업 파일이 손상되어 되돌릴 수 없습니다(%d곳). %s' % (len(bad), INTEGRITY))
        n = self._write_regions([(self.byid[i], self._backup_provider(i)) for i in ids], 'r')
        st = self.scan(ids, stage='check')
        wrong = [i for i in ids if st[i] != 'original']
        if wrong:
            raise PatchError('%s 후 확인에서 %d곳이 원본과 다릅니다. %s' % (label, len(wrong), INTEGRITY))
        return n

    # ------------------------------------------------------------------ recovery
    def recover(self, prefer='resume'):
        """finish or revert an interrupted install/uninstall. -> None | 'resumed' | 'reverted'"""
        j = self.journal.load()
        if not j:
            return None
        self.log('지난번 작업(%s, %s 시작)이 끝나지 않았습니다. 복구를 시작합니다.' % ('설치' if j['op'] == 'install' else '제거', j['started']))
        ids = j['ids']
        states = self.scan(ids)
        self.journal.reopen('recover')
        if j['op'] == 'install' and prefer == 'resume':
            need = [i for i in ids if states[i] != 'installed']
            work_ok = j.get('work') and os.path.normcase(j['work']) == os.path.normcase(self.work_dir)
            if work_ok and not self._verify_streams(need):
                self.log('만들어 둔 한글 데이터가 남아 있어 설치를 이어서 끝냅니다(%d곳).' % len(need))
                self._write_regions([(self.byid[i], self._stream_provider(i)) for i in need], 'w')
                st = self.scan(ids, stage='check')
                if all(st[i] == 'installed' for i in ids):
                    self._finish_install(len(ids))
                    self.journal.end('resumed')
                    self._cleanup_work()
                    self.log('중단되었던 설치를 마저 끝냈습니다.')
                    return 'resumed'
                self.log('이어서 쓰기 후 확인이 맞지 않아 원본으로 되돌립니다.')
                states = st
        need = [i for i in ids if states[i] != 'original']
        self.log('중단된 작업의 구역 %d곳을 원본으로 되돌립니다.' % len(need))
        self._restore(need, '되돌리기')
        self.journal.end('reverted')
        self.log('중단된 작업을 원본 상태로 되돌렸습니다.')
        return 'reverted'

    # ------------------------------------------------------------------ install
    def _extract(self):
        os.makedirs(self.work_dir, exist_ok=True)
        segs = self.krp.segments
        paths = [os.path.join(self.work_dir, 'seg_%02d.bin' % i) for i in range(len(segs))]
        done = [0]

        def one(i):
            p = paths[i]
            if os.path.exists(p) and os.path.getsize(p) == segs[i][3]:
                h = hashlib.sha256()
                with open(p, 'rb') as f:
                    for c in iter(lambda: f.read(1 << 20), b''):
                        h.update(c)
                if h.hexdigest() == segs[i][4]:
                    return
            self.krp.extract_segment(i, p)
        with ThreadPoolExecutor(min(len(segs), 2)) as ex:     # each xz decoder holds a 64 MB dictionary
            for _ in ex.map(one, range(len(segs))):
                done[0] += 1
                self.on_progress('extract', done[0], len(segs))
        return paths

    def _cleanup_work(self):
        if os.path.isdir(self.work_dir):
            shutil.rmtree(self.work_dir, ignore_errors=True)

    def _finish_install(self, n):
        _atomic_json(os.path.join(self.backup_dir, 'installed.json'),
                     dict(patch=self.m['patch_version'], buildid=self.buildid, regions=n,
                          game_dir=self.locate().game_dir, time=time.strftime('%Y-%m-%d %H:%M:%S')))

    def _space_check(self, build_ids, backup_bytes):
        segs = sum(s[3] for s in self.krp.segments)
        streams = sum(self.byid[i]['len'] for i in build_ids)
        zop = sum(self.byid[i]['len'] for i in build_ids if self.byid[i]['m'] == 'bgfa') * 3
        need_work = segs + streams + zop + (64 << 20)
        need = {}
        for path, n in ((self.work_dir, need_work), (self.backup_dir, backup_bytes)):
            d = os.path.splitdrive(os.path.abspath(path))[0].lower()
            need.setdefault(d, [path, 0])[1] += n
        for d, (path, n) in need.items():
            free = sysinfo.free_bytes(path)
            if free < n:
                raise PatchError('%s 드라이브의 빈 공간이 부족합니다(필요 %.0f MB, 남은 공간 %.0f MB).' % (d.upper() or path, n / 1e6, free / 1e6))

    def install(self, dry_run=False):
        t0 = time.time()
        g = self.locate()
        self.log('게임 폴더: %s' % g.game_dir)
        self._raise_errors(self.check(write=not dry_run))
        self._acquire_lock()
        try:
            if not dry_run:
                r = self.recover('resume')
                if r == 'resumed':
                    return dict(action='resumed', secs=time.time() - t0)
            states = self.scan()
            overall, counts = self.summarize(states)
            self.log('현재 상태: 원본 %d / 한글 %d / 알 수 없음 %d (전체 %d곳)' % (counts['original'], counts['installed'],
                                                                         counts['unknown'], len(states)))
            if overall == 'unknown':
                raise PatchError('게임 파일 중 %d곳이 원본도 한글판도 아닌 상태입니다(다른 판, 다른 모드, 손상). %s 그 뒤 다시 설치하세요.'
                                 % (counts['unknown'], INTEGRITY))
            if overall == 'installed':
                self.log('이미 한글패치 %s 이(가) 설치되어 있습니다.' % self.m['patch_version'])
                return dict(action='already', secs=time.time() - t0)
            todo = sorted(i for i, s in states.items() if s == 'original')
            if overall == 'partial':
                inst = [i for i, s in states.items() if s == 'installed']
                nob = [i for i in inst if not self.store.has(i, self.byid[i]['pre'])]
                self.log('일부만 설치된 상태입니다(%d곳 설치됨). 나머지 %d곳을 설치합니다.' % (len(inst), len(todo)))
                if nob:
                    self.log('주의: 이미 한글인 %d곳은 백업이 없어 나중에 제거할 때 Steam 무결성 확인이 필요할 수 있습니다.' % len(nob))
            need_backup = [i for i in todo if not self.store.has(i, self.byid[i]['pre'])]
            self._space_check(todo, 0 if dry_run else sum(self.byid[i]['len'] for i in need_backup))
            if self.cancel.is_set():
                raise PatchError('취소했습니다.')
            # ---- build everything first
            self.log('패치 데이터를 풉니다.')
            seg_paths = self._extract()
            ctx = builder.Ctx(g.game_dir, os.path.join(g.game_dir, self.m['oodle']['file']), seg_paths, self.work_dir,
                              self.backup_dir, self.m['fonts'], self.byid)
            self.log('한글 데이터를 만듭니다(%d곳, 작업 %d개 동시). 몇 분 걸립니다.' % (len(todo), self.jobs))
            recs = [self.byid[i] for i in todo]
            try:
                br = builder.run(ctx, recs, self.jobs, progress=lambda d, t, x: self.on_progress('build', d, t),
                                 cancel=self.cancel)
            except KeyboardInterrupt:
                raise PatchError('취소했습니다. 게임 파일은 바뀌지 않았습니다.')
            fails = br['failures']
            if fails:
                f0 = fails[0]
                self.log('만들기 실패 %d건, 첫 오류: %s' % (len(fails), f0.get('error')))
            self.log('만든 결과 %d곳의 해시를 모두 확인합니다.' % len(todo))
            bad = self._verify_streams(todo)
            if bad or fails:
                plans = sorted({self.byid[i]['plan'] for i in bad if i in self.byid})
                raise PatchError('만든 결과 중 %d곳이 기대한 값과 다릅니다(%s). 게임 파일에는 아무것도 쓰지 않았습니다. '
                                 '이 PC에서는 이 패치를 설치할 수 없습니다 - 기록을 제작자에게 보내 주세요.'
                                 % (max(len(bad), len(fails)), ', '.join(plans[:6])))
            build_info = dict(build_secs=round(br['secs'], 1), worker_peak_max=max(br['peaks'].values() or [0]),
                              worker_peak_sum=sum(br['peaks'].values()), workers=len(br['peaks']))
            if dry_run:
                self.log('시험 실행: %d곳 모두 기대한 결과와 같습니다. 게임 파일은 바꾸지 않았습니다.' % len(todo))
                self._cleanup_work()
                return dict(action='dry-run', regions=len(todo), secs=time.time() - t0, main_peak=sysinfo.peak_memory()[1],
                            **build_info)
            if self.cancel.is_set():
                raise PatchError('취소했습니다. 게임 파일은 바뀌지 않았습니다.')
            # ---- backup originals
            self.log('원본 구역 %d곳을 백업합니다: %s' % (len(need_backup), self.backup_dir))
            meta = dict(appid=self.appid, buildid=self.buildid, patch=self.m['patch_version'])

            def items():
                bycas = {}
                for i in need_backup:
                    bycas.setdefault(self.byid[i]['cas'], []).append(self.byid[i])
                for cas, rs in sorted(bycas.items()):
                    with open(self.cas_path(cas), 'rb') as f:
                        for r in sorted(rs, key=lambda r: r['off']):
                            f.seek(r['off'])
                            yield r['id'], f.read(r['len']), r['pre']
            try:
                self.store.add(items(), meta, progress=lambda n: self.on_progress('backup', n, len(need_backup)) if n % 200 == 0 else None)
            except (BackupError, OSError) as ex:
                raise PatchError('원본 백업에 실패했습니다(게임 파일은 바뀌지 않았습니다): %s' % ex)
            bad = self.store.verify([(i, self.byid[i]['pre']) for i in todo])
            if bad:
                raise PatchError('백업 확인 실패 %d곳(게임 파일은 바뀌지 않았습니다).' % len(bad))
            # ---- write
            self.log('게임 파일에 씁니다(%d곳). 끝날 때까지 끄지 마세요.' % len(todo))
            self.journal.begin('install', todo, work=self.work_dir, patch=self.m['patch_version'])
            tw = time.time()
            self._write_regions([(self.byid[i], self._stream_provider(i)) for i in todo], 'w')
            write_secs = time.time() - tw
            self.log('쓴 결과를 다시 읽어 확인합니다.')
            st = self.scan(stage='check')
            wrong = [i for i in todo if st[i] != 'installed']
            if wrong:
                self.log('확인 실패 %d곳 - 원본으로 되돌립니다.' % len(wrong))
                self._restore(todo, '되돌리기')
                self.journal.end('reverted-after-verify')
                raise PatchError('쓴 결과 확인에 실패해 원본으로 되돌렸습니다.')
            self._finish_install(len(todo))
            self.journal.end('done')
            self._cleanup_work()
            self.log('설치를 마쳤습니다. 한글패치 %s (%d곳)' % (self.m['patch_version'], len(todo)))
            return dict(action='installed', regions=len(todo), secs=time.time() - t0, write_secs=write_secs,
                        main_peak=sysinfo.peak_memory()[1], **build_info)
        finally:
            self.close()

    # ------------------------------------------------------------------ uninstall
    def uninstall(self, dry_run=False, keep_backup=False):
        t0 = time.time()
        g = self.locate()
        self.log('게임 폴더: %s' % g.game_dir)
        self._raise_errors(self.check(write=not dry_run, need_oodle=False))
        self._acquire_lock()
        try:
            if not dry_run and self.journal.load():
                self.recover('revert')
            states = self.scan()
            overall, counts = self.summarize(states)
            self.log('현재 상태: 원본 %d / 한글 %d / 알 수 없음 %d' % (counts['original'], counts['installed'], counts['unknown']))
            if counts['unknown']:
                raise PatchError('게임 파일 중 %d곳이 원본도 한글판도 아닌 상태라 백업으로 되돌릴 수 없습니다. %s' % (counts['unknown'], INTEGRITY))
            todo = sorted(i for i, s in states.items() if s == 'installed')
            if not todo:
                self.log('한글패치가 설치되어 있지 않습니다(이미 원본 상태).')
                if not dry_run and not keep_backup:
                    self.store.remove()
                return dict(action='already-original', secs=time.time() - t0)
            missing = [i for i in todo if not self.store.has(i, self.byid[i]['pre'])]
            if missing:
                raise PatchError('백업에 원본이 없는 구역이 %d곳 있습니다. %s' % (len(missing), INTEGRITY))
            bad = self.store.verify([(i, self.byid[i]['pre']) for i in todo])
            if bad:
                raise PatchError('백업 파일이 손상되었습니다(%d곳). %s' % (len(bad), INTEGRITY))
            if dry_run:
                self.log('시험 실행: 백업 %d곳이 모두 온전합니다. 게임 파일은 바꾸지 않았습니다.' % len(todo))
                return dict(action='dry-run', regions=len(todo), secs=time.time() - t0)
            self.log('원본으로 되돌립니다(%d곳). 끝날 때까지 끄지 마세요.' % len(todo))
            self.journal.begin('uninstall', todo, patch=self.m['patch_version'])
            self._restore(todo, '제거')
            self.journal.end('done')
            if not keep_backup:
                self.store.remove()
            self.log('제거를 마쳤습니다. 게임 파일이 원본과 같습니다.')
            return dict(action='uninstalled', regions=len(todo), secs=time.time() - t0)
        finally:
            self.close()
