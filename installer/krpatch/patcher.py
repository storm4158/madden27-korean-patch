"""v0.2 installer core: scan / install / uninstall / recover. No UI code: callers pass callbacks.

    p = Patcher(data_dir=r'...\\data', game_dir=None, on_progress=cb, on_log=log, cancel=threading.Event())
    p.recover()                      # call once at start (finishes nothing, only puts back an interrupted transaction)
    rep = p.scan()                   # read-only: per-component counts + what install would do
    res = p.install()                # components=('text', 'captions'), dry_run=False
    res = p.uninstall()

Rules (design 4): only locations that hold the tested original (pre) are written, with the tested result (post);
post = already applied; anything else is skipped (after trying relocation). Bundles are all-or-nothing, 'requires'
needs the named bundles. Every result is hashed before it is written and every write is read back.
on_progress(stage, done, total) with stage in STAGES; on_log(text) gets Korean one-line messages.
Failures raise PatchError(korean_message); a cancel raises PatchCancelled (a PatchError)."""
import copy
import errno
import hashlib
import importlib.util
import os
import shutil
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from . import builder, gamedir, sysinfo, textcore, statefile, report, upgrade
from .backup import BlobStore, BackupError
from .journal import Journal, JournalError
from .krpfile import Krp, KrpError

INSTALLER_VERSION = '0.2.2'
sha256 = lambda b: hashlib.sha256(b).hexdigest()

STAGES = {'recover': '중단된 작업 복구', 'scan': '상태 확인', 'relocate': '옮겨진 위치 찾기',
          'captions_scan': '자막 표식 확인', 'extract': '패치 데이터 풀기', 'build': '한글 데이터 만들기',
          'verify': '결과 확인', 'backup': '원본 백업', 'write': '게임 파일 쓰기', 'check': '쓴 결과 다시 확인',
          'captions': '자막 표식 쓰기', 'captions_revert': '자막 표식 되돌리기', 'restore': '원본 되돌리기',
          'undo': '이전 판 한글 걷어내기', 'font': '자막 글꼴 만들기'}
GAME_PROCS = ('madden27.exe',)          # EA app / EA services are allowed (design 4-4)
TXN_BYTES = 8 << 20
TXN_COUNT = 2000
COMPONENTS = ('text', 'captions')


class PatchError(Exception):
    pass


class PatchCancelled(PatchError):
    def __init__(self, msg, result=None):
        super().__init__(msg)
        self.result = result


class Problem:
    def __init__(self, level, code, text):
        self.level, self.code, self.text = level, code, text

    def as_dict(self):
        return dict(level=self.level, code=self.code, text=self.text)

    def __repr__(self):
        return '[%s] %s' % (self.level, self.text)


def _test_crash_after():
    v = os.environ.get('KRPATCH_TEST_CRASH_AFTER')
    return int(v) if v else None


def load_wmx_engine():
    """wmx.wmxengine (W2). Searched as a package (frozen exe / dist2 on sys.path), then next to krpatch."""
    try:
        from wmx import wmxengine            # noqa: F401
        return wmxengine
    except ImportError:
        pass
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    p = os.path.join(here, 'wmx', 'wmxengine.py')
    if os.path.exists(p):
        if 'wmxengine' in sys.modules:
            return sys.modules['wmxengine']
        spec = importlib.util.spec_from_file_location('wmxengine', p)
        mod = importlib.util.module_from_spec(spec)
        sys.modules['wmxengine'] = mod
        try:
            spec.loader.exec_module(mod)
        except Exception:
            sys.modules.pop('wmxengine', None)
            raise
        return mod
    return None


def _cap_dict(obj):
    """ScanResult / apply() result -> plain dict of counts (best effort: W2 owns the exact shape)."""
    if obj is None:
        return {}
    s = getattr(obj, 'summary', None)
    if s is None and isinstance(obj, dict):
        s = obj.get('summary', obj)
    if callable(s):
        s = s()
    return dict(s) if isinstance(s, dict) else {}


def _progress_adapter(cb, stage):
    """W2 may call progress(done, total) or progress(stage, done, total) or progress(done, total, text): use the
    first two numbers."""
    def f(*args, **kw):
        nums = [a for a in args if isinstance(a, (int, float)) and not isinstance(a, bool)]
        if len(nums) >= 2:
            cb(stage, int(nums[0]), int(nums[1]))
    return f


def _first_int(d, *keys):
    for k in keys:
        v = d.get(k)
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            return int(v)
    return None


class Patcher:
    def __init__(self, data_dir=None, krp_path=None, wmx_path=None, game_dir=None, state_root=None, jobs=None,
                 on_progress=None, on_log=None, cancel=None, allow_running=False, relocate=True,
                 cross_seconds=180.0, cross_max=50, wmx_engine=None, old_krps=()):
        if data_dir and not krp_path:
            krp_path = os.path.join(data_dir, 'text.krp')
        if data_dir and not wmx_path:
            wmx_path = os.path.join(data_dir, 'captions.wmx')
        self.krp_path = krp_path if krp_path and os.path.exists(krp_path) else None
        self.krp_given = krp_path
        self.wmx_path = wmx_path if wmx_path and os.path.exists(wmx_path) else None
        self.wmx_given = wmx_path
        self._game_dir_arg = game_dir
        self.old_krps = [p for p in old_krps if p and os.path.exists(p)]   # text.krp of the installed version
        self._old_rows = None
        self._stashed = set()
        self.paths = statefile.Paths(state_root)
        self.jobs = jobs or os.cpu_count() or 4
        self.on_progress = on_progress or (lambda stage, done, total: None)
        self._on_log = on_log or (lambda text: None)
        self.cancel = cancel or threading.Event()
        self.allow_running = allow_running
        self.relocate = relocate
        self.cross_seconds = cross_seconds
        self.cross_max = cross_max
        self._wmx_engine = wmx_engine
        self.game = None
        self._krp = None
        self._m = None
        self._lock = None
        self._logf = None
        self.store = BlobStore(self.paths.backup)
        self.last_scan = None          # detail of the last text scan (for the record file)
        self.last_result = None

    # ------------------------------------------------------------------ basics
    def log(self, text):
        if self._logf:
            try:
                self._logf.write('%s %s\n' % (time.strftime('%H:%M:%S'), report.mask_text(text)))
                self._logf.flush()
            except OSError:
                pass
        self._on_log(text)

    def _open_log(self, op):
        try:
            os.makedirs(self.paths.logs, exist_ok=True)
            self._logf = open(os.path.join(self.paths.logs, '%s_%s.log' % (op, time.strftime('%Y%m%d_%H%M%S'))),
                              'a', encoding='utf-8')
        except OSError:
            self._logf = None

    def _close_log(self):
        if self._logf:
            try:
                self._logf.close()
            except OSError:
                pass
            self._logf = None

    @property
    def manifest(self):
        if self._m is None:
            if not self.krp_path:
                raise PatchError('글자 패치 데이터(text.krp)가 없습니다: %s' % (self.krp_given or '(지정 안 됨)'))
            try:
                self._krp = Krp(self.krp_path)
                self._m = self._krp.manifest
            except (KrpError, OSError, ValueError) as ex:
                raise PatchError('글자 패치 데이터를 읽을 수 없습니다: %s' % ex)
        return self._m

    @property
    def writes(self):
        return self.manifest['writes']

    def text_meta(self):
        if not self.krp_path:
            return None
        m = self.manifest
        h = getattr(self._krp, 'header', {}) or {}
        return dict(file=os.path.basename(self.krp_path), format=m.get('format') or h.get('format'),
                    patch_version=m.get('patch_version'),
                    target_build=str(m.get('target_build') or h.get('target_build') or m.get('buildid') or '') or None,
                    game_version=m.get('game_version') or h.get('game_version'),
                    writes=len(m['writes']), plans=[p.get('name') for p in m.get('plans') or []],
                    bytes=sum(w['len'] for w in m['writes']))

    @property
    def caption_backup_path(self):
        """backup of the masked caption rows (WMX2): same file for install, repair and uninstall."""
        return self.paths.caption_backup

    def _engine_kw(self, fn):
        """keyword arguments only the engine knows: backup_path (W2 WMX2). Older engines/fakes do not get it."""
        import inspect
        try:
            params = inspect.signature(fn).parameters
        except (TypeError, ValueError):
            return {}
        if 'backup_path' in params or any(p.kind == p.VAR_KEYWORD for p in params.values()):
            os.makedirs(os.path.dirname(self.caption_backup_path), exist_ok=True)
            return {'backup_path': self.caption_backup_path}
        return {}

    def wmx_engine(self):
        if self._wmx_engine is None:
            try:
                self._wmx_engine = load_wmx_engine()
            except Exception as ex:
                raise PatchError('자막 표식 모듈을 불러오지 못했습니다: %s' % ex)
        return self._wmx_engine

    def info(self):
        return dict(installer=INSTALLER_VERSION, text=self.text_meta(),
                    captions=dict(file=os.path.basename(self.wmx_path), bytes=os.path.getsize(self.wmx_path))
                    if self.wmx_path else None,
                    state_root=self.paths.root)

    def locate(self):
        if self.game is None:
            g = gamedir.locate(self._game_dir_arg)
            if g is None:
                raise PatchError('Madden NFL 27 설치 폴더를 찾지 못했습니다. 게임 폴더를 직접 지정하세요.')
            self.game = g
            if g.game_dir:
                self.paths = statefile.paths_for_game(self.paths.root, g.game_dir)
        return self.game

    def cas_path(self, rel):
        return os.path.join(self.locate().game_dir, *rel.split('/'))

    def version_match(self):
        """True / False / None (unknown). gameVersion first, Steam buildid second."""
        g = self.locate()
        tm = self.text_meta() if self.krp_path else None
        if tm and tm.get('game_version') and g.game_version:
            return tm['game_version'] == g.game_version
        if tm and tm.get('target_build') and g.buildid:
            return str(tm['target_build']) == str(g.buildid)
        return None

    def journal(self):
        g = self.locate()
        return Journal(self.paths.state, g.game_dir, dict(game_version=g.game_version, buildid=g.buildid))

    def _acquire_lock(self):
        if self._lock:
            return
        os.makedirs(os.path.dirname(self.paths.lock), exist_ok=True)
        f = open(self.paths.lock, 'a+')
        try:
            import msvcrt
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        except ImportError:
            pass
        except OSError:
            f.close()
            raise PatchError('다른 한글 패치 설치 프로그램이 이미 실행 중입니다.')
        self._lock = f

    def close(self):
        if self._lock:
            try:
                self._lock.close()
            except OSError:
                pass
            self._lock = None

    def _check_cancel(self, wrote=False, result=None):
        if self.cancel.is_set():
            if wrote:
                raise PatchCancelled('취소했습니다. 이미 쓴 곳은 그대로 두었습니다(다시 설치하면 이어서 하고, 제거하면 되돌립니다).',
                                     result)
            raise PatchCancelled('취소했습니다. 게임 파일은 바뀌지 않았습니다.', result)

    # ------------------------------------------------------------------ checks
    def text_cas(self):
        if not self.krp_path:
            return []
        return sorted({w['cas'] for w in self.writes})

    def caption_cas(self):
        eng = None
        if self.wmx_path:
            try:
                eng = self.wmx_engine()
            except PatchError:
                eng = None
        if eng is None:
            return []
        try:
            fn = getattr(eng, 'cas_paths', None)
            if fn:
                return list(fn(self.wmx_path))
            wf = getattr(eng, 'WmxFile', None)          # W2: wmxformat.WmxFile(path).cas = relative CAS paths
            if wf:
                return list(wf(self.wmx_path).cas)
        except Exception:
            return []
        return []

    def check(self, write=True, components=COMPONENTS):
        """-> [Problem]; level 'error' blocks install/uninstall."""
        P = []
        try:
            g = self.locate()
        except PatchError as ex:
            return [Problem('error', 'no_game', str(ex))]
        if not os.path.isdir(g.game_dir) or not g.valid:
            P.append(Problem('error', 'no_game', '게임 폴더가 아닙니다(Madden27.exe와 Data\\Win32\\superbundlelayout가 있어야 함): %s'
                             % g.game_dir))
            return P
        if g.source == 'steam' and g.fully_installed is False:
            P.append(Problem('warn', 'steam_state', '스팀에서 게임이 업데이트·확인 중일 수 있습니다(StateFlags=%s). '
                                                    '업데이트가 끝난 뒤 설치하는 것이 좋습니다.' % g.state_flags))
        if 'text' in components and not self.krp_path:
            P.append(Problem('warn', 'no_text', '글자 패치 데이터(text.krp)가 없어 글자 한글화는 건너뜁니다.'))
        if 'captions' in components and not self.wmx_path:
            P.append(Problem('warn', 'no_captions', '자막 데이터(captions.wmx)가 없어 글자 한글화만 합니다.'))
        if 'captions' in components and self.wmx_path:
            try:
                if self.wmx_engine() is None:
                    P.append(Problem('warn', 'no_wmx_engine', '자막 표식 모듈(wmx)이 없어 자막 표식은 건너뜁니다.'))
            except PatchError as ex:
                P.append(Problem('warn', 'no_wmx_engine', str(ex)))
        vm = self.version_match() if self.krp_path else None
        if vm is False:
            tm = self.text_meta()
            P.append(Problem('info', 'version', '게임 버전(%s)이 이 패치를 시험한 버전(%s)과 다릅니다. 맞는 곳만 적용합니다.'
                             % (g.game_version or g.buildid, tm.get('game_version') or tm.get('target_build'))))
        if 'text' in components and self.krp_path:
            dll = os.path.join(g.game_dir, (self.manifest.get('oodle') or {}).get('file', 'oo2core_9_win64.dll'))
            if not os.path.exists(dll):
                P.append(Problem('warn', 'oodle', '게임 폴더에 압축 모듈(oo2core_9_win64.dll)이 없어 글자 데이터를 만들 수 없습니다.'))
        if write:
            procs = sysinfo.process_names()
            if any(p in procs for p in GAME_PROCS):
                P.append(Problem('warn' if self.allow_running else 'error', 'running',
                                 '게임(Madden27.exe)이 실행 중입니다. 게임을 끄고 다시 시도하세요.'))
            if sysinfo.under_program_files(g.game_dir) and not sysinfo.is_admin():
                P.append(Problem('error', 'admin', '게임이 Program Files 아래에 있어 관리자 권한이 필요합니다. 관리자 권한으로 다시 실행하세요.'))
            else:
                rels = []
                if 'text' in components:
                    rels += self.text_cas()
                if 'captions' in components:
                    rels += self.caption_cas()
                P += self._writable_problems(rels)
        return P

    def _writable_problems(self, rels):
        locked = []
        for rel in sorted(set(rels)):
            p = self.cas_path(rel)
            if not os.path.exists(p):
                continue
            try:
                with open(p, 'r+b'):
                    pass
            except OSError:
                locked.append(rel)
        if locked:
            return [Problem('error', 'locked', '게임 파일 %d개를 쓰기용으로 열 수 없습니다(다른 프로그램이 사용 중이거나 권한 없음, 예: %s). '
                                              '게임·런처를 끄고 다시 시도하세요.' % (len(locked), locked[0]))]
        return []

    def _raise_errors(self, problems):
        for p in problems:
            if p.level in ('warn', 'info'):
                self.log(('주의: ' if p.level == 'warn' else '') + p.text)
        errs = [p for p in problems if p.level == 'error']
        if errs:
            raise PatchError('\n'.join(p.text for p in errs))

    # ------------------------------------------------------------------ recovery
    def _same_build(self):
        """the game is provably the build that the last recorded run worked on"""
        old = (statefile.load_installed(self.paths) or {}).get('game') or {}
        g = self.locate()
        if not g.game_version or old.get('game_version') != g.game_version:
            return False
        return not (old.get('buildid') and g.buildid) or str(old['buildid']) == str(g.buildid)

    def _explain_old_journal(self):
        """0.2.0/0.2.1 journals hold only the bytes from before. Name the other side from what we know."""
        rows = {}
        for r in self._known_rows():
            rows.setdefault((r['cas'], r['off']), []).append(r)
        cap = [None]

        def explain(rel, off, before):
            h = sha256(before)
            for r in rows.get((rel, off), ()):
                if h == r['post']:                        # an uninstall was interrupted: finish it
                    o = self.store.read(r['pre']) if self._store_ok() and not self.store.verify([r['pre']]) else None
                    return dict(after=o, after_sha=r['pre'], redo=True)
                if h == r['pre']:
                    return dict(after=None, after_sha=r['post'], redo=False)
            if self.wmx_path:
                try:
                    if cap[0] is None:
                        cap[0] = self.wmx_engine().JournalExplainer(self.wmx_path)
                    return cap[0](rel, off, before)
                except (AttributeError, PatchError, OSError, ValueError):
                    return None
            return None
        return explain

    def recover(self):
        """settle an interrupted transaction (text or captions). -> None | dict. A location whose bytes are neither side
        of that transaction (the game was updated or repaired meanwhile) is never written."""
        j = self.journal()
        pend = j.pending()
        if not pend:
            return None
        self.log('지난번 작업이 끝나지 않았습니다(%s, %s 시작). 그 구간을 정리합니다.' % (pend.get('tag'), pend.get('started')))
        self._prepare_store()
        try:
            r = j.recover(self.locate().game_dir, explain=self._explain_old_journal(), same_build=self._same_build())
        except (JournalError, OSError) as ex:
            raise PatchError('중단된 작업을 정리하지 못했습니다(게임 파일을 열 수 없음). 게임·런처를 끄고 다시 시도하세요: %s' % ex)
        if r:
            if r['restored']:
                self.log('중단된 작업의 %d곳을 원래대로 돌려놓았습니다.' % r['restored'])
            if r.get('damaged'):
                self.log('주의: 중단 기록이 손상돼 되돌릴 수 없습니다. 따로 보관하고 계속합니다. %s을 권합니다.' % report.INTEGRITY_HINT)
            elif r['skipped']:
                self.log('중단된 뒤 게임 파일이 바뀐 %d곳은 건드리지 않았습니다(게임 업데이트·무결성 검사로 보임).' % len(r['skipped']))
            d = statefile.load_installed(self.paths) or {}
            d.setdefault('recoveries', []).append(dict(time=time.strftime('%Y-%m-%d %H:%M:%S'), tag=r['tag'],
                                                       restored=r['restored'], skipped=len(r['skipped']),
                                                       damaged=r.get('damaged')))
            statefile.save_installed(self.paths, d)
        return r

    # ------------------------------------------------------------------ known locations of our results
    def _known_rows(self, table=None, with_krp=True):
        """every location that may hold a result of ours, one row per (cas, off, result): the installed version's
        text.krp, this text.krp, the state table (newest knowledge last)"""
        if self._old_rows is None:
            self._old_rows = []
            for p in self.old_krps:
                if self.krp_path and os.path.normcase(os.path.abspath(p)) == os.path.normcase(os.path.abspath(self.krp_path)):
                    continue
                try:
                    self._old_rows += [self._row(w) for w in Krp(p).writes]
                except (KrpError, OSError, ValueError, KeyError) as ex:
                    self.log('주의: 설치된 판의 글자 데이터를 읽지 못했습니다: %s' % ex)
        out = {upgrade.key(r): r for r in self._old_rows}
        if with_krp and self.krp_path:
            for w in self.writes:
                r = self._row(w)
                out[upgrade.key(r)] = r
        for k, r in (table or statefile.TargetTable(self.paths)).rows.items():
            out[k] = dict(r, a=(out.get(k) or {}).get('a'))
        return list(out.values())

    @staticmethod
    def _row(w, t=None):
        return dict(id=w['id'], cas=t.cas if t else w['cas'], off=t.off if t else w['off'], len=w['len'], pre=w['pre'],
                    post=w['post'], bundle=w.get('bundle'), requires=list(w.get('requires') or []), pa=w.get('pa'), a=w.get('anchor'))

    def _prepare_store(self):
        """make the backup usable: a damaged or missing index is rebuilt from the data files."""
        try:
            self.store.index
        except OSError as ex:
            raise PatchError('원본 백업 폴더를 읽을 수 없습니다: %s' % ex)
        if self.store.damaged:
            rows = sorted(self._known_rows(), key=lambda r: (r['cas'], r['off']))
            n = self.store.rebuild([(r['pre'], r['len']) for r in rows])
            self.log('백업 목록이 손상돼 백업 파일에서 다시 만들었습니다(원본 %d곳을 찾음).' % n)

    def _survey(self, rows, stage='scan'):
        """-> {key: 'post' (our result) | 'pre' (original) | 'other' | 'gone' (no such file/position)}"""
        out = {}
        bycas = {}
        for r in rows:
            bycas.setdefault(r['cas'], {}).setdefault((r['off'], r['len']), []).append(r)
        n = 0
        for cas, locs in sorted(bycas.items()):
            p = self.cas_path(cas)
            size = os.path.getsize(p) if os.path.exists(p) else -1
            f = open(p, 'rb') if size >= 0 else None
            try:
                for (off, ln), lst in sorted(locs.items()):
                    h = None
                    if f and off + ln <= size:
                        f.seek(off)
                        h = sha256(f.read(ln))
                    for r in lst:
                        out[upgrade.key(r)] = 'gone' if h is None else 'post' if h == r['post'] else \
                            'pre' if h == r['pre'] else 'other'
                    n += len(lst)
                    if n % 500 < len(lst):
                        self.on_progress(stage, min(n, len(rows)), len(rows))
            finally:
                if f:
                    f.close()
        return out

    def _look_up(self, rows):
        """state of all known rows, following results that a game update moved.
        -> (present rows (moved ones with their new position), keys present, state by key, unsettled locations)"""
        st = self._survey(rows)
        present = [r for r in rows if st[upgrade.key(r)] == 'post']
        keys = {upgrade.key(r) for r in present}
        locs = {}
        for r in rows:
            locs.setdefault((r['cas'], r['off']), []).append(r)
        lost = {loc: lst for loc, lst in locs.items()
                if not any(st[upgrade.key(r)] in ('post', 'pre') for r in lst)}
        if lost and self.relocate:
            pseudo, src = [], []
            self.log('정해진 자리에서 확인되지 않는 %d곳이 옮겨졌는지 찾습니다.' % len(lost))
            first = {r['pre']: r['a'] for r in rows if r.get('a')}         # how the original begins
            for lst in lost.values():
                for r in lst:
                    for a in dict.fromkeys((r.get('pa'), first.get(r['pre']))):
                        pseudo.append(dict(id=len(src), cas=r['cas'], off=r['off'], len=r['len'], pre=r['post'],
                                           post=r['pre'], anchor=a, bundle=None, requires=[]))
                        src.append(r)
            sc = textcore.TextScanner(self.locate().game_dir, pseudo, relocate=True, cross_seconds=min(60.0, self.cross_seconds),
                                      cross_max=self.cross_max, cancel=self.cancel,
                                      progress=self.on_progress)
            try:
                found = sc.scan()
            except textcore.Cancelled:
                self._check_cancel()
                raise
            moved = 0
            seen = {(r['cas'], r['off']) for r in present}
            for i, r in enumerate(src):
                if not found[i].targets:
                    continue
                lost.pop((r['cas'], r['off']), None)            # our result or the original, just elsewhere
                for t in found[i].targets:
                    if t.state == 'pre' and (t.cas, t.off) not in seen:       # pseudo 'pre' = our result
                        seen.add((t.cas, t.off))
                        present.append(dict(r, cas=t.cas, off=t.off, was=(r['cas'], r['off'])))
                        keys.add(upgrade.key(r))
                        keys.add((t.cas, t.off, r['post']))
                        moved += 1
            if moved:
                self.log('게임 업데이트로 옮겨진 예전 한글 %d곳을 찾았습니다.' % moved)
        return present, keys, st, lost

    # ------------------------------------------------------------------ status (cheap, read-only)
    def status(self):
        d = statefile.load_installed(self.paths)
        pend = None
        try:
            pend = self.journal().pending()
        except PatchError:
            pass
        return dict(installed=d, journal=pend, backup=dict(dir=self.paths.backup, blobs=self.store.count(),
                                                           bytes=self.store.total_bytes()) if self._store_ok() else None)

    def _store_ok(self):
        try:
            self.store.index
            return True
        except (BackupError, OSError, ValueError):
            return False

    # ------------------------------------------------------------------ text scan + plan
    def _hints(self, rows):
        """{write id: [(cas, off)]}: known positions other than the nominal one, matched by the original's hash"""
        nominal = {(w['cas'], w['off']) for w in self.writes}
        bypre = {}
        for w in self.writes:
            bypre.setdefault(w['pre'], []).append(w['id'])
        out = {}
        for r in rows:
            ids = bypre.get(r['pre'])
            if ids and (r['cas'], r['off']) not in nominal:
                out.setdefault(r['id'] if r['id'] in ids else ids[0], []).append((r['cas'], r['off']))
        return {i: list(dict.fromkeys(v)) for i, v in out.items()}

    def _scan_text(self):
        """-> (scanner, states, dict(olds, known, held, have)). Old results with a backup count as 'pre' (Target.olds)."""
        self._prepare_store()
        table = statefile.TargetTable(self.paths)
        known = self._known_rows(table)
        present, held, st, lost = self._look_up(known)
        now = {(w['pre'], w['post']) for w in self.writes}
        olds = [r for r in present if (r['pre'], r['post']) not in now]
        have = self._backup_have({r['pre'] for r in olds}) if olds else {}
        if olds:
            self.log('이전 판의 한글 %d곳이 있습니다(원본 백업 있음 %d곳).' % (len(olds), sum(1 for r in olds if have[r['pre']])))
        cache = {}

        def original(sha_):
            if sha_ not in cache:
                if len(cache) > 256:
                    cache.clear()
                cache[sha_] = self.store.read(sha_)
            return cache[sha_]
        sc = textcore.TextScanner(self.locate().game_dir, self.writes, hints=self._hints(list(table.rows.values()) + present),
                                  relocate=self.relocate, cross_seconds=self.cross_seconds, cross_max=self.cross_max,
                                  progress=self.on_progress, cancel=self.cancel, log=self.log,
                                  undo=[r for r in olds if have[r['pre']]], read_original=original)
        try:
            states = sc.scan()
        except textcore.Cancelled:
            self._check_cancel()
            raise
        return sc, states, dict(olds=olds, known=known, held=held, have=have)

    def _decide(self, states, info, build_failed=()):
        have = info['have']
        if info['olds']:
            for w in self.writes:
                if w['pre'] not in have:
                    have[w['pre']] = self.store.has(w['pre'])
        while True:
            u = upgrade.decide(self.writes, states, info['olds'], info['known'], info['held'], have, build_failed)
            todo = {w['pre'] for w, t in u.again} - info.setdefault('verified', set())
            if not todo:
                return u
            bad = self.store.verify(sorted(todo))            # only what is really going to be put back
            info['verified'] |= todo
            for x in bad:
                have[x] = False

    def _text_counts(self, states, plan, build_failed=(), written=None, up=None):
        byid = {w['id']: w for w in self.writes}
        skipped = {}
        for i, r in plan.reason.items():
            skipped[r] = skipped.get(r, 0) + 1
        apply_ids = [i for i in plan.ok if states[i].status == 'pre']
        already = [i for i in plan.ok if states[i].status == 'post']
        per_plan = {}
        for w in self.writes:
            pp = per_plan.setdefault(w.get('plan', '?'), dict(total=0, apply=0, already=0, skipped=0))
            pp['total'] += 1
            if w['id'] in plan.ok:
                pp['apply' if states[w['id']].status == 'pre' else 'already'] += 1
            else:
                pp['skipped'] += 1
        return dict(selected=True, total=len(self.writes),
                    upgraded=sum(1 for i in apply_ids if any(t.olds for t in states[i].targets)),
                    old_undone=len(up.undo) if up else 0, old_kept=len(up.keep) if up else 0,
                    applied=len(apply_ids), already=len(already),
                    skipped=skipped, skipped_total=sum(skipped.values()),
                    build_mismatch=len([i for i in build_failed if i in byid]),
                    base_ok=plan.bundle_ok('BASE') if 'BASE' in plan.bundles else None,
                    bundles_failed=sorted(b for b, v in plan.bundles.items() if not v['ok']),
                    unknown_bundles=plan.unknown_bundles,
                    stranded=len(plan.stranded),
                    relocated=sum(1 for i in plan.ok if states[i].relocated),
                    targets_to_write=sum(len(states[i].pre_targets()) for i in apply_ids),
                    written_targets=written, per_plan=per_plan)

    def _scan_detail(self, states, plan):
        byid = {w['id']: w for w in self.writes}
        rows = []
        for w in self.writes:
            st = states[w['id']]
            if w['id'] in plan.ok and not st.relocated:
                continue
            rows.append(dict(id=w['id'], plan=w.get('plan'), cas=w['cas'], off=w['off'], status=st.status,
                             ok=w['id'] in plan.ok, reason=plan.reason.get(w['id']),
                             targets=[t.as_list() for t in st.targets if t.how != 'nominal'] or None,
                             bundle=w.get('bundle')))
        return dict(rows=rows, bundles={b: dict(ok=v['ok'], bad=v['bad'][:50], members=len(v['members']))
                                        for b, v in plan.bundles.items()},
                    stranded=plan.stranded[:200], writes=len(byid))

    # ------------------------------------------------------------------ captions scan
    def _scan_captions(self):
        eng = self.wmx_engine()
        if eng is None:
            return None, dict(selected=True, available=False, error='자막 표식 모듈 없음')
        self.log('자막 표식 자리를 확인합니다.')
        try:
            sr = eng.scan(self.locate().game_dir, self.wmx_path, relocate=self.relocate,
                          progress=_progress_adapter(self.on_progress, 'captions_scan'), cancel=self.cancel)
        except Exception as ex:
            if self.cancel.is_set():
                raise PatchCancelled('취소했습니다. 게임 파일은 바뀌지 않았습니다.')
            return None, dict(selected=True, available=True, error='%s: %s' % (type(ex).__name__, ex))
        s = _cap_dict(sr)
        total = _first_int(s, 'total', 'rows', 'clips')
        pre = _first_int(s, 'pre', 'original') or 0
        post = _first_int(s, 'post', 'applied', 'installed') or 0
        other = (_first_int(s, 'other', 'unknown') or 0) + (_first_int(s, 'missing') or 0)
        if total is not None and other == 0:
            other = max(0, total - pre - post)
        summ = {k: v for k, v in s.items() if k != 'per_cas'}
        return sr, dict(selected=True, available=True, total=total, pre=pre, post=post, other=other,
                        relocated=_first_int(s, 'relocated_rows', 'relocated', 'moved') or 0, summary=summ)

    # ------------------------------------------------------------------ public scan
    def scan(self, components=COMPONENTS):
        """read-only: what is installed and what install would do. -> dict(game, version_match, problems, text, captions)"""
        t0 = time.time()
        g = self.locate()
        problems = self.check(write=False, components=components)
        out = dict(game=g.as_dict(), version_match=self.version_match() if self.krp_path else None,
                   problems=[p.as_dict() for p in problems], journal=self.journal().pending() if g.valid else None)
        if any(p.level == 'error' for p in problems):
            out.update(text=None, captions=None, secs=time.time() - t0)
            return out
        if 'text' in components:
            if self.krp_path:
                sc, states, info = self._scan_text()
                up = self._decide(states, info)
                states, plan = up.states, up.plan
                tc = self._text_counts(states, plan, up=up)
                tc['scan_stats'] = sc.stats
                todo, kept_ids = self._stranded_plan(states, plan, {w['id']: w for w in self.writes})
                tc['stranded_to_revert'] = len({w['id'] for w, t in todo})
                tc['stranded_kept'] = len(kept_ids)
                self.last_scan = self._scan_detail(states, plan)
                out['text'] = tc
            else:
                out['text'] = dict(selected=True, missing_data=True)
        if 'captions' in components:
            if self.wmx_path:
                _, cc = self._scan_captions()
                cc['applied'] = cc.get('pre', 0)
                cc['already'] = cc.get('post', 0)
                cc['skipped'] = cc.get('other', 0)
                out['captions'] = cc
            else:
                out['captions'] = dict(selected=True, missing_data=True)
        out['secs'] = round(time.time() - t0, 2)
        return out

    # ------------------------------------------------------------------ build helpers
    def _extract(self):
        os.makedirs(self.paths.work, exist_ok=True)
        segs = self._krp.segments
        paths = [os.path.join(self.paths.work, 'seg_%02d.bin' % i) for i in range(len(segs))]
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
            self._krp.extract_segment(i, p)
        if segs:
            with ThreadPoolExecutor(min(len(segs), 2)) as ex:     # each xz decoder holds a 64 MB dictionary
                for _ in ex.map(one, range(len(segs))):
                    done[0] += 1
                    self.on_progress('extract', done[0], len(segs))
        return paths

    def _cleanup_work(self):
        if os.path.isdir(self.paths.work):
            shutil.rmtree(self.paths.work, ignore_errors=True)

    def _relocated_fonts(self, scanner):
        fonts = copy.deepcopy(self.manifest.get('fonts'))
        if not fonts or not isinstance(fonts.get('inputs'), dict):
            return fonts
        for name, src in fonts['inputs'].items():
            if not isinstance(src, dict) or 'cas' not in src or 'sha' not in src:
                continue
            off = scanner.locate_blob(src['cas'], src['off'], src['len'], src['sha'], src.get('anchor'))
            if off is None:
                self.log('주의: 글꼴 재료(%s)를 게임 파일에서 찾지 못했습니다. 글꼴 조립이 실패할 수 있습니다.' % name)
            elif off != src['off']:
                self.log('글꼴 재료(%s)의 위치가 옮겨져 있어 따라갑니다.' % name)
                src['off'] = off
        return fonts

    def _source(self, wid, states, byid):
        """where the result bytes of write wid come from: ('copy', Target) | ('stream', build_id)"""
        w = byid[wid]
        t = states[wid].post_target()
        if t:
            return ('copy', t)
        if w.get('alias_of') is not None:
            t2 = states[w['alias_of']].post_target()
            if t2:
                return ('copy', t2)
            return ('stream', w['alias_of'])
        return ('stream', wid)

    def _stream_path(self, wid):
        return os.path.join(self.paths.work, 'streams', '%05d.bin' % wid)

    def _read_source(self, src, ln):
        kind, x = src
        if kind == 'copy':
            with open(self.cas_path(x.cas), 'rb') as f:
                f.seek(x.off)
                return f.read(ln)
        with open(self._stream_path(x), 'rb') as f:
            return f.read()

    def _need_build(self, plan, states, byid):
        """ids to assemble (non-alias writes, or the source of an alias) for the writes that will be written."""
        need = set()
        for i in plan.ok:
            if states[i].status != 'pre':
                continue
            kind, x = self._source(i, states, byid)
            if kind == 'stream' and x not in self._stashed:
                need.add(x)
        return sorted(need)

    def _build(self, ids, states, scanner, byid):
        """-> set of failed build ids"""
        if not ids:
            return set()
        seg_paths = self._extract()
        reloc = {}
        for w in self.writes:
            st = states[w['id']]
            t = (st.pre_targets() or [st.post_target()] or [None])[0] if st.targets else None
            reloc[w['id']] = dict(w, cas=t.cas, off=t.off) if t else w
        g = self.locate()
        ctx = builder.Ctx(g.game_dir, os.path.join(g.game_dir, (self.manifest.get('oodle') or {}).get('file', 'oo2core_9_win64.dll')),
                          seg_paths, self.paths.work, self.paths.backup, self._relocated_fonts(scanner), reloc)
        self.log('한글 데이터를 만듭니다(%d곳, 작업 %d개 동시). 몇 분 걸릴 수 있습니다.' % (len(ids), self.jobs))
        try:
            br = builder.run(ctx, [reloc[i] for i in ids], self.jobs,
                             progress=lambda d, t, x: self.on_progress('build', d, t), cancel=self.cancel)
        except KeyboardInterrupt:
            self._check_cancel()
            raise PatchCancelled('취소했습니다. 게임 파일은 바뀌지 않았습니다.')
        failed = {f['id'] for f in br['failures'] if f.get('id') is not None}
        if br['failures']:
            f0 = br['failures'][0]
            self.log('만들기 실패 %d건(첫 오류: %s)' % (len(br['failures']), f0.get('error')))
            # a failed zopfli job has no id: its write fails later through the missing stream file
        self._build_info = dict(build_secs=round(br['secs'], 1), worker_peak_max=max(br['peaks'].values() or [0]),
                                workers=len(br['peaks']))
        return failed

    def _verify_sources(self, plan, states, byid, failed):
        """hash every result that would be written; -> set of write ids whose result is not the tested one."""
        bad = set()
        ids = sorted(i for i in plan.ok if states[i].status == 'pre')
        cache = {}
        for n, i in enumerate(ids):
            w = byid[i]
            src = self._source(i, states, byid)
            if src[0] == 'stream' and src[1] in failed:
                bad.add(i)
                continue
            key = (src[0], src[1].key() if src[0] == 'copy' else src[1])
            if key not in cache:
                try:
                    b = self._read_source(src, w['len'])
                    cache[key] = (len(b), sha256(b))
                except OSError:
                    cache[key] = (-1, None)
            ln, h = cache[key]
            if ln != w['len'] or h != w['post']:
                bad.add(i)
            if (n + 1) % 200 == 0 or n + 1 == len(ids):
                self.on_progress('verify', n + 1, len(ids))
        return bad

    # ------------------------------------------------------------------ transactions
    def _make_txns(self, items, branks, byid, reverse=False):
        """items: [(w, target)] -> [(tag, [(w, target)])]: one transaction per bundle, other writes batched by size."""
        groups = {}
        for w, t in items:
            groups.setdefault(w.get('bundle') or None, []).append((w, t))
        units = []
        for b, lst in groups.items():
            lst.sort(key=lambda x: (x[1].cas, x[1].off))
            if b:
                units.append((textcore.order_key(lst[0][0], branks), b, lst))
            else:
                for w, t in lst:
                    units.append((textcore.order_key(w, branks)[:4] + (t.cas, t.off), None, [(w, t)]))
        units.sort(key=lambda u: u[0], reverse=reverse)
        txns = []
        cur = None
        for key, b, lst in units:
            if b:
                if cur:
                    txns.append(cur)
                    cur = None
                txns.append(('bundle:%s' % b, list(lst)))
                continue
            sz = lst[0][1].len
            if cur is None or cur[2] + sz > TXN_BYTES or len(cur[1]) >= TXN_COUNT or cur[3] != key[0]:
                if cur:
                    txns.append(cur[:2])
                cur = ['batch:r%d' % key[0], [], 0, key[0]]
            cur[1].extend(lst)
            cur[2] += sz
        if cur:
            txns.append(cur[:2])
        return [(t[0], t[1]) for t in txns]

    def _run_txns(self, journal, txns, data_fn, expect_before, stage, counter, redo=False):
        """write every transaction: record originals -> sync journal -> write -> commit.
        data_fn(w, t) -> bytes to write; expect_before(w, t) -> set of acceptable sha256 of the current bytes.
        counter: [n] shared count of written targets (test crash hook)."""
        crash = _test_crash_after()
        total = sum(len(lst) for _, lst in txns)
        done = 0
        for tag, lst in txns:
            self._check_cancel(wrote=counter[0] > 0)
            payload = []
            for w, t in lst:
                b = data_fn(w, t)
                if len(b) != t.len:
                    raise PatchError('내부 오류: 쓸 데이터 길이가 다릅니다(쓰기 %d)' % w['id'])
                payload.append((w, t, b))
            journal.begin(tag)
            files = {}
            try:
                for w, t, b in payload:
                    p = self.cas_path(t.cas)
                    if p not in files:
                        files[p] = open(p, 'r+b')
                    f = files[p]
                    f.seek(t.off)
                    before = f.read(t.len)
                    if sha256(before) not in expect_before(w, t):
                        raise PatchError('쓰기 직전에 게임 파일 내용이 바뀌었습니다(%s). 다시 시도하세요.' % t.cas)
                    journal.record(p, t.off, before, after=b, redo=redo)
                journal.sync()
                for w, t, b in payload:
                    f = files[self.cas_path(t.cas)]
                    f.seek(t.off)
                    if crash is not None and counter[0] >= crash:
                        f.write(b[:len(b) // 2])
                        f.flush()
                        os.fsync(f.fileno())
                        os._exit(97)
                    f.write(b)
                    counter[0] += 1
                    done += 1
                    if done % 50 == 0 or done == total:
                        self.on_progress(stage, done, total)
                for f in files.values():
                    f.flush()
            finally:
                for f in files.values():
                    f.close()
            journal.commit()
        return done

    def _guarded(self, txns, data_fn, expect_before, stage, counter, redo=False, on_stop=None):
        """_run_txns; when it stops half-way the open transaction is settled at once, not at the next start."""
        j = self.journal()
        try:
            return self._run_txns(j, txns, data_fn, expect_before, stage, counter, redo=redo)
        except Exception as ex:
            j.abort_close()
            try:
                self.recover()
                if on_stop:
                    on_stop()
            except (PatchError, OSError) as ex2:
                self.log('주의: 중단된 구간은 다음에 실행할 때 정리합니다(%s).' % ex2)
            if isinstance(ex, OSError):
                if ex.errno == errno.ENOSPC:
                    raise PatchError('디스크 공간이 부족해 멈췄습니다. 쓰던 구간은 되돌렸습니다. 공간을 비우고 다시 실행하세요.')
                raise PatchError('파일을 쓰지 못해 멈췄습니다(쓰던 구간은 되돌렸습니다): %s' % ex)
            raise
        except BaseException:
            j.abort_close()
            raise

    def _undo_rows(self, rows, counter, stage='undo', on_stop=None):
        """put the originals back at rows that hold one of our results; dependents first."""
        items = [(r, textcore.Target(r['cas'], r['off'], r['len'], 'post', 'table')) for r in rows]
        branks = textcore.bundle_ranks([dict(r) for r in rows])
        txns = self._make_txns(items, branks, None, reverse=True)
        self._guarded(txns, lambda w, t: self.store.read(w['pre']), lambda w, t: {w['post']}, stage, counter, redo=True,
                      on_stop=on_stop)
        return self._read_back(items, 'pre')

    def _stash_current(self, again):
        """keep the present results that are taken away and written again, so that they need not be assembled again."""
        os.makedirs(os.path.join(self.paths.work, 'streams'), exist_ok=True)
        for w, t in again:
            if w['id'] in self._stashed:
                continue
            with open(self.cas_path(t.cas), 'rb') as f:
                f.seek(t.off)
                b = f.read(t.len)
            if sha256(b) != w['post']:
                raise PatchError('확인하는 동안 게임 파일 내용이 바뀌었습니다(%s). 다시 시도하세요.' % t.cas)
            with open(self._stream_path(w['id']), 'wb') as f:
                f.write(b)
            self._stashed.add(w['id'])

    # ------------------------------------------------------------------ install
    def install(self, components=COMPONENTS, dry_run=False, caption_font_path=None):
        """-> result dict (see the development notes). Raises PatchError / PatchCancelled."""
        t0 = time.time()
        components = tuple(components)
        self._open_log('install')
        try:
            g = self.locate()
            self.log('설치기 %s / 게임 폴더: %s (%s, 버전 %s%s)' % (INSTALLER_VERSION, g.game_dir, gamedir.STORE_NAMES.get(g.source, g.source),
                                                          g.game_version or '알 수 없음', ', 빌드 %s' % g.buildid if g.buildid else ''))
            self._raise_errors(self.check(write=not dry_run, components=components))
            self._acquire_lock()
            if not dry_run:
                self.recover()
            res = dict(action=None, installer=INSTALLER_VERSION, game=g.as_dict(),
                       version_match=self.version_match() if self.krp_path else None, components=list(components))
            self._build_info = {}
            # ---------------- text: scan, plan, build, verify
            text_do = 'text' in components and self.krp_path is not None
            txt = None
            write_items = []
            if 'text' in components and not text_do:
                res['text'] = dict(selected=True, missing_data=True)
            if text_do:
                byid = {w['id']: w for w in self.writes}
                self._stashed = set()
                scanner, base_states, info = self._scan_text()
                up = self._decide(base_states, info)
                states, plan = up.states, up.plan
                self.log('글자: 쓸 곳 %d / 이미 적용 %d / 건너뜀 %d (전체 %d)' % (
                    sum(1 for i in plan.ok if states[i].status == 'pre'), sum(1 for i in plan.ok if states[i].status == 'post'),
                    len(plan.reason), len(self.writes)))
                if info['olds']:
                    self.log('이전 판의 한글: 새 한글로 바꾸거나 걷어낼 곳 %d / 그대로 둘 곳 %d%s' % (
                        len(up.undo), len(up.keep), ' / 글꼴 교체로 다시 쓸 곳 %d' % len(up.again) if up.again else ''))
                if scanner.stats['delta'] + scanner.stats['search'] + scanner.stats['cross'] + scanner.stats['recorded']:
                    self.log('옮겨진 자리 따라가기: 기록 %d, 같은 거리 %d, 찾기 %d, 다른 파일 %d' % (
                        scanner.stats['recorded'], scanner.stats['delta'], scanner.stats['search'], scanner.stats['cross']))
                need = self._need_build(plan, states, byid)
                self._space_check(need, plan, states, dry_run, sum(t.len for w, t in up.again))
                self._check_cancel()
                self._complete_originals(states, plan, byid, scanner)
                failed = self._build(need, states, scanner, byid)
                self._check_cancel()
                build_failed = set(failed) | self._verify_sources(plan, states, byid, failed)
                if build_failed:
                    self.log('조립 결과가 기대값과 다른 %d곳은 쓰지 않습니다(같은 묶음도 함께 건너뜀).' % len(build_failed))
                    up = self._decide(base_states, info, build_failed)
                    states, plan = up.states, up.plan
                if up.again:
                    # results of this version that stand on a bundle which is exchanged: away first, then again
                    self._stash_current(up.again)
                    states = dict(states)
                    for w, t in up.again:
                        n = textcore.WState(w['id'])
                        n.targets = [textcore.Target(x.cas, x.off, x.len, 'pre', x.how, [self._row(w, x)])
                                     if x is t or (x.cas, x.off) == (t.cas, t.off) else x for x in states[w['id']].targets]
                        states[w['id']] = n
                for i in sorted(plan.ok):
                    for t in states[i].pre_targets():
                        write_items.append((byid[i], t))
                txt = dict(byid=byid, states=states, plan=plan, build_failed=build_failed, scanner=scanner, up=up)
                again_ids = {w['id'] for w, t in up.again}
                res['text'] = self._text_counts(up.states, plan, build_failed, up=up)
                res['text']['rewritten'] = len(again_ids)
                res['text']['scan_stats'] = scanner.stats
                self.last_scan = self._scan_detail(states, plan)
                if plan.unknown_bundles:
                    self.log('주의: 패치 데이터에 없는 선행 묶음 이름 %s - 그 쓰기들은 건너뜁니다.' % ', '.join(plan.unknown_bundles))
                txt['undo'] = up.undo + [self._row(w, t) for w, t in up.again]
                txt['stranded_todo'], kept_ids = self._stranded_plan(states, plan, byid)
                res['text']['reverted_stranded'] = 0 if not dry_run else len({w['id'] for w, t in txt['stranded_todo']})
                res['text']['stranded_to_revert'] = len({w['id'] for w, t in txt['stranded_todo']})
                res['text']['stranded_kept'] = len(kept_ids)
            # ---------------- captions scan
            cap_sr = None
            cap_do = 'captions' in components and self.wmx_path is not None
            if 'captions' in components and not cap_do:
                res['captions'] = dict(selected=True, missing_data=True)
            if cap_do:
                cap_sr, cc = self._scan_captions()
                res['captions'] = cc
                if cap_sr is None:
                    cap_do = False
                    cc.setdefault('applied', 0)
                    cc.setdefault('already', 0)
                    cc.setdefault('skipped', 0)
                else:
                    cc['applied'], cc['already'], cc['skipped'] = cc['pre'], cc['post'], cc['other']
                    self.log('자막 표식: 쓸 곳 %d / 이미 적용 %d / 건너뜀 %d' % (cc['pre'], cc['post'], cc['other']))
            res.update(self._build_info)
            if dry_run:
                res['action'] = 'dry-run'
                res['secs'] = round(time.time() - t0, 1)
                res['message'] = report.judge(res)
                self.log('시험 실행: 게임 파일은 바꾸지 않았습니다.')
                self._cleanup_work()
                self.last_result = res
                return res
            self._check_cancel()
            nothing_text = not write_items and not (txt and (txt.get('stranded_todo') or txt.get('undo')))
            nothing_cap = not cap_do or not (res['captions'].get('pre') or 0)
            if nothing_text and nothing_cap and (res.get('text') or {}).get('applied', 0) == 0:
                res['action'] = 'already'
            # ---------------- backup + state before writing
            counter = [0]
            partial = lambda: self._save_state('partial', res, txt, write_items)
            if write_items:
                self._backup(write_items)
            if txt is not None:
                self._save_state('installing', res, txt, write_items)
            if txt is not None and txt['undo']:
                self.log('이전 판의 한글 %d곳을 먼저 원본으로 되돌립니다. 끝날 때까지 끄지 마세요.' % len(txt['undo']))
                try:
                    wrong = self._undo_rows(txt['undo'], counter, on_stop=partial)
                except PatchCancelled as ex:
                    ex.result = res
                    raise
                if wrong:
                    partial()
                    raise PatchError('이전 판의 한글을 되돌린 뒤 확인에서 %d곳이 원본과 다릅니다. %s을 하세요.'
                                     % (len(wrong), report.INTEGRITY_HINT))
            if write_items:
                self.log('게임 파일에 씁니다(글자 %d곳). 끝날 때까지 끄지 마세요.' % len(write_items))
                branks = textcore.bundle_ranks(self.writes)
                txns = self._make_txns(write_items, branks, txt['byid'])
                states, byid = txt['states'], txt['byid']
                cache = {}

                def data_fn(w, t):
                    src = self._source(w['id'], states, byid)
                    key = (src[0], src[1].key() if src[0] == 'copy' else src[1])
                    b = cache.get(key)
                    if b is None:
                        b = self._read_source(src, w['len'])
                        if sha256(b) != w['post']:
                            raise PatchError('내부 오류: 쓸 데이터의 해시가 다릅니다(쓰기 %d)' % w['id'])
                        if len(b) <= (1 << 20) and len(cache) < 512:
                            cache[key] = b
                    return b
                tw = time.time()
                try:
                    self._guarded(txns, data_fn, lambda w, t: {w['pre']}, 'write', counter, on_stop=partial)
                except PatchCancelled as ex:
                    ex.result = res
                    raise
                res['write_secs'] = round(time.time() - tw, 2)
                # ---- read back
                self.log('쓴 결과를 다시 읽어 확인합니다.')
                wrong = self._read_back(write_items, 'post')
                if wrong:
                    self.log('확인 실패 %d곳 - 이번에 쓴 글자 자리를 원본으로 되돌립니다.' % len(wrong))
                    self._restore_targets(write_items)
                    self._save_state('partial', res, txt, [])
                    raise PatchError('쓴 결과 확인에 실패해 이번에 쓴 글자 자리를 원본으로 되돌렸습니다(디스크 문제일 수 있음).')
                res['text']['written_targets'] = len(write_items)
            # ---------------- our old results whose bundle/prerequisite is not met -> original (English, not □)
            if txt is not None and txt.get('stranded_todo'):
                res['text']['reverted_stranded'] = self._revert_stranded(txt['stranded_todo'], res, txt, write_items,
                                                                         counter)
            # ---------------- captions
            if cap_do and (res['captions'].get('pre') or 0) > 0:
                self._check_cancel(wrote=counter[0] > 0, result=res)
                self.log('자막 표식을 씁니다. 끝날 때까지 끄지 마세요.')
                j = self.journal()
                try:
                    eng = self.wmx_engine()
                    r = eng.apply(g.game_dir, self.wmx_path, cap_sr, j,
                                  progress=_progress_adapter(self.on_progress, 'captions'),
                                  cancel=self.cancel, **self._engine_kw(eng.apply))
                    j.finish()
                    self._merge_caption_result(res['captions'], r)
                    if isinstance(r, dict) and r.get('cancelled'):
                        self._save_state('partial', res, txt, write_items)
                        raise PatchCancelled('취소했습니다. 이미 쓴 곳은 그대로 두었습니다(다시 설치하면 이어서 하고, 제거하면 되돌립니다).', res)
                except PatchCancelled:
                    raise
                except Exception as ex:
                    j.abort_close()
                    try:
                        self.recover()
                    except PatchError:
                        pass
                    res['captions']['error'] = '%s: %s' % (type(ex).__name__, ex)
                    self.log('자막 표식 쓰기 실패: %s' % res['captions']['error'])
                    if self.cancel.is_set():
                        self._save_state('partial', res, txt, write_items)
                        raise PatchCancelled('취소했습니다. 이미 쓴 곳은 그대로 두었습니다(다시 설치하면 이어서 하고, 제거하면 되돌립니다).', res)
            # ---------------- caption font (optional, for the caption app)
            if caption_font_path:
                res['caption_font'] = self.make_caption_font(caption_font_path)
            res['action'] = res['action'] or 'installed'
            res['secs'] = round(time.time() - t0, 1)
            res['message'] = report.judge(res)
            self._save_state('installed', res, txt, write_items, settle=True)
            self._cleanup_work()
            self.log('%s: %s' % (res['message']['title'], res['message']['text']))
            self.last_result = res
            return res
        finally:
            self.close()
            self._close_log()

    def _merge_caption_result(self, cc, r):
        """W2 apply() keys: written, already, skipped_other, changed_since_scan, xor_mismatch, open_fail,
        verify_ok, verify_fail, cancelled (+ older/fake names applied/skipped)."""
        d = _cap_dict(r) if not isinstance(r, dict) else dict(r)
        cc['apply_result'] = {k: v for k, v in d.items() if isinstance(v, (int, float, str, bool, type(None)))}
        a = _first_int(d, 'written', 'applied')
        if a is not None:
            cc['applied'] = a
        cc['masked_written'] = _first_int(d, 'masked_written') or 0
        cc['masked_no_backup'] = _first_int(d, 'masked_no_backup') or 0
        if 'skipped_other' in d or 'changed_since_scan' in d:
            extra = sum(_first_int(d, k) or 0 for k in ('changed_since_scan', 'xor_mismatch', 'open_fail',
                                                        'masked_no_backup'))
            cc['skipped'] = (cc.get('other') or 0) + extra
        elif _first_int(d, 'skipped') is not None:
            cc['skipped'] = _first_int(d, 'skipped')
        vf = _first_int(d, 'verify_fail') or 0
        of = _first_int(d, 'open_fail') or 0
        if vf or of:
            cc['error'] = '자막 표식 %s' % ', '.join(x for x in (('다시 확인 실패 %d곳' % vf) if vf else '',
                                                             ('파일 열기 실패 %d곳' % of) if of else '') if x)

    def _caption_font_source(self, fontchain):
        """original (pre-install) bytes of the game's Seol variable font RES, decoded, or None. Looked up in the game
        file (still original), then in our content-addressed backup (after install the RES holds our font)."""
        src = getattr(fontchain, 'CAPTION_SRC', None)
        if not isinstance(src, dict) or not src.get('sha'):
            return None
        stream = None
        try:
            p = self.cas_path(src['cas'])
            if os.path.exists(p):
                with open(p, 'rb') as f:
                    f.seek(src['off'])
                    b = f.read(src['len'])
                if sha256(b) == src['sha']:
                    stream = b
            if stream is None and self._store_ok() and self.store.has(src['sha']):
                stream = self.store.read(src['sha'])
            if stream is None:
                return None
            from . import blocks, oodle as _oodle
            dll = os.path.join(self.locate().game_dir, 'oo2core_9_win64.dll')
            return blocks.decode(stream, blocks.parse(stream)[0], _oodle.get(dll))
        except Exception as ex:
            self.log('주의: 자막 글꼴 재료를 읽지 못했습니다: %s' % ex)
            return None

    def make_caption_font(self, out_path):
        """fontchain.make_caption_font(game_dir, out_path) (W3). -> True/False, never raises."""
        try:
            from . import fontchain
            fn = getattr(fontchain, 'make_caption_font', None)
            if fn is None:
                self.log('주의: 자막 글꼴 만들기 기능이 아직 없습니다(fontchain.make_caption_font).')
                return False
            self.on_progress('font', 0, 1)
            import inspect
            params = inspect.signature(fn).parameters
            kw = {}
            if 'var_bytes' in params:
                vb = self._caption_font_source(fontchain)
                if vb is not None:
                    kw['var_bytes'] = vb
            if 'backup_dir' in params:
                kw['backup_dir'] = self.paths.backup
            if 'log' in params:
                kw['log'] = self.log
            ok = bool(fn(self.locate().game_dir, out_path, **kw))
            self.on_progress('font', 1, 1)
            if not ok:
                self.log('주의: 자막 글꼴을 만들지 못했습니다(기본 글꼴로 표시).')
            return ok
        except Exception as ex:
            self.log('주의: 자막 글꼴을 만들지 못했습니다: %s' % ex)
            return False

    @staticmethod
    def _keep_set(items, have):
        """items: [(w, key)] locations holding our result that we would like to put back; have: pre sha -> backup ok.
        -> (keep keys, number kept for lack of backup). A location without backup stays; then its whole bundle and
        every bundle it requires stay too (a Korean asset must keep its Korean font; a bundle is all-or-nothing)."""
        keep = {k for w, k in items if not have.get(w['pre'])}
        no_backup = len(keep)
        changed = True
        while changed:
            changed = False
            kept_b = {w.get('bundle') for w, k in items if k in keep and w.get('bundle')}
            needed = {b for w, k in items if k in keep for b in (w.get('requires') or [])}
            for w, k in items:
                if k not in keep and w.get('bundle') and (w['bundle'] in kept_b or w['bundle'] in needed):
                    keep.add(k)
                    changed = True
        return keep, no_backup

    def _backup_have(self, shas):
        have = {}
        for sha_ in shas:
            if sha_ not in have:
                have[sha_] = self._store_ok() and self.store.has(sha_)
        bad = set(self.store.verify(sorted(x for x, ok in have.items() if ok))) if have else set()
        for x in bad:
            have[x] = False
        return have

    def _stranded_plan(self, states, plan, byid):
        """post locations of writes that are not wanted any more (bundle broken / prerequisite not met).
        -> ([(w, target)] to put back from the backup, {ids kept because the backup is missing})"""
        items = [(byid[i], t) for i in plan.stranded for t in states[i].targets if t.state == 'post']
        if not items:
            return [], set()
        have = self._backup_have({w['pre'] for w, t in items})
        keep, _ = self._keep_set([(w, (t.cas, t.off)) for w, t in items], have)
        todo = [(w, t) for w, t in items if (t.cas, t.off) not in keep]
        kept_ids = {w['id'] for w, t in items if (t.cas, t.off) in keep}
        return todo, kept_ids

    def _revert_stranded(self, todo, res, txt, write_items, counter):
        n_ids = len({w['id'] for w, t in todo})
        self.log('묶음·선행 조건이 맞지 않는 예전 한글 %d곳을 원본(영어)으로 되돌립니다(□ 방지).' % n_ids)
        try:
            wrong = self._undo_rows([self._row(w, t) for w, t in todo], counter, 'restore',
                                    on_stop=lambda: self._save_state('partial', res, txt, write_items))
        except PatchCancelled as ex:
            ex.result = res
            raise
        if wrong:
            raise PatchError('되돌린 뒤 확인에서 %d곳이 원본과 다릅니다. %s을 하세요.' % (len(wrong), report.INTEGRITY_HINT))
        return n_ids

    def _space_check(self, need, plan, states, dry_run, stash=0):
        segs = sum(s[3] for s in self._krp.segments) if need else 0
        byid = {w['id']: w for w in self.writes}
        streams = sum(byid[i]['len'] for i in need)
        zop = sum(byid[i]['len'] for i in need if byid[i].get('m') == 'bgfa') * 3
        need_work = (segs + streams + zop + (64 << 20) if need else 0) + stash
        backup = 0
        if not dry_run:
            bs = {}
            for i in plan.ok:                         # journal: before + after bytes of the biggest transaction
                bs[byid[i].get('bundle')] = bs.get(byid[i].get('bundle'), 0) + byid[i]['len']
            backup = 2 * max([TXN_BYTES * 2] + [n for b, n in bs.items() if b]) if (need or stash) else 0
            seen = set()
            for i in plan.ok:
                if states[i].status == 'pre' and byid[i]['pre'] not in seen and not self.store.has(byid[i]['pre']):
                    seen.add(byid[i]['pre'])
                    backup += byid[i]['len']
        req = {}
        for path, n in ((self.paths.work, need_work), (self.paths.backup, backup)):
            d = os.path.splitdrive(os.path.abspath(path))[0].lower()
            req.setdefault(d, [path, 0])[1] += n
        for d, (path, n) in req.items():
            if n and sysinfo.free_bytes(path) < n:
                raise PatchError('%s 드라이브의 빈 공간이 부족합니다(필요 %.0f MB, 남은 공간 %.0f MB).'
                                 % (d.upper() or path, n / 1e6, sysinfo.free_bytes(path) / 1e6))

    def _complete_originals(self, states, plan, byid, scanner):
        """the assembler reads an original that lies under an old result from the backup by its hash. When the new write
        covers a different stretch than the old one, that stretch is not in the backup yet: put it there."""
        todo = {}
        for i in plan.ok:
            for t in states[i].pre_targets():
                if t.olds and not self.store.has(byid[i]['pre']):
                    todo[byid[i]['pre']] = t

        def gen():
            for sha_, t in todo.items():
                with open(self.cas_path(t.cas), 'rb') as f:
                    f.seek(t.off)
                    yield sha_, scanner.with_originals(f.read(t.len), t.off, t.olds)
        if todo:
            try:
                self.store.add(gen(), dict(installer=INSTALLER_VERSION))
            except (BackupError, OSError) as ex:
                raise PatchError('원본 백업에 실패했습니다(게임 파일은 바뀌지 않았습니다): %s' % ex)

    def _backup(self, items):
        todo = {}
        for w, t in items:
            if w['pre'] not in todo and not self.store.has(w['pre']):
                todo[w['pre']] = (w, t)
        self.log('원본 %d곳을 백업합니다: %s' % (len(todo), self.paths.backup))

        def gen():
            bycas = {}
            for sha, (w, t) in todo.items():
                bycas.setdefault(t.cas, []).append((sha, w, t))
            for cas, lst in sorted(bycas.items()):
                with open(self.cas_path(cas), 'rb') as f:
                    for sha, w, t in sorted(lst, key=lambda x: x[2].off):
                        f.seek(t.off)
                        yield sha, f.read(t.len)
        try:
            self.store.add(gen(), dict(installer=INSTALLER_VERSION),
                           progress=lambda n: self.on_progress('backup', n, len(todo)) if n % 100 == 0 or n == len(todo) else None)
        except (BackupError, OSError) as ex:
            raise PatchError('원본 백업에 실패했습니다(게임 파일은 바뀌지 않았습니다): %s' % ex)
        need = sorted({w['pre'] for w, t in items})
        bad = self.store.verify(need)
        if bad:
            raise PatchError('백업 확인 실패 %d곳(게임 파일은 바뀌지 않았습니다).' % len(bad))

    def _read_back(self, items, which):
        wrong = []
        bycas = {}
        for w, t in items:
            bycas.setdefault(t.cas, []).append((w, t))
        n = 0
        for cas, lst in sorted(bycas.items()):
            with open(self.cas_path(cas), 'rb') as f:
                for w, t in sorted(lst, key=lambda x: x[1].off):
                    f.seek(t.off)
                    if sha256(f.read(t.len)) != w[which]:
                        wrong.append((w, t))
                    n += 1
                    if n % 200 == 0 or n == len(items):
                        self.on_progress('check', n, len(items))
        return wrong

    def _restore_targets(self, items):
        """write the backup originals back to targets that currently hold post (used after a failed read-back)."""
        branks = textcore.bundle_ranks(self.writes)
        txns = self._make_txns(list(items), branks, None, reverse=True)
        cancel, self.cancel = self.cancel, threading.Event()          # must run to the end
        try:
            self._guarded(txns, lambda w, t: self.store.read(w['pre']),
                          lambda w, t: {w['post'], w['pre']} | {self._cur_sha(t)}, 'restore', [0], redo=True)
        finally:
            self.cancel = cancel

    def _cur_sha(self, t):
        with open(self.cas_path(t.cas), 'rb') as f:
            f.seek(t.off)
            return sha256(f.read(t.len))

    def _save_state(self, status, res, txt, write_items, settle=False):
        d = statefile.load_installed(self.paths) or {}
        g = self.locate()
        d.update(installer_version=INSTALLER_VERSION, status=status, game=g.as_dict())
        comps = d.setdefault('components', {})
        if txt is not None:
            table = statefile.TargetTable(self.paths)
            states, plan, byid = txt['states'], txt['plan'], txt['byid']
            for i in plan.ok:
                for t in states[i].targets:
                    table.add(byid[i], t.cas, t.off)
            for w, t in write_items:
                table.add(w, t.cas, t.off)
            for r in txt['up'].olds:                      # older results stay known until they are really gone
                if (r['cas'], r['off'], r['post']) not in table.rows:
                    table.rows[(r['cas'], r['off'], r['post'])] = {k: v for k, v in r.items() if k not in ('was', 'a')}
            if settle:
                self._settle_table(table)
            table.save()
            relocated = {}
            for i in plan.ok:
                rl = [[t.cas, t.off, t.how] for t in states[i].targets if t.how != 'nominal']
                if rl:
                    relocated[str(i)] = rl
            d['relocated'] = relocated
            tm = self.text_meta()
            tc = res.get('text') or {}
            comps['text'] = dict(installed=(tc.get('applied', 0) + tc.get('already', 0)) > 0, patch=tm,
                                 applied=tc.get('applied'), already=tc.get('already'), skipped=tc.get('skipped_total'),
                                 base_ok=tc.get('base_ok'))
        cc = res.get('captions')
        if cc and not cc.get('missing_data'):
            comps['captions'] = dict(installed=(cc.get('applied') or 0) + (cc.get('already') or 0) > 0,
                                     file=os.path.basename(self.wmx_path) if self.wmx_path else None,
                                     applied=cc.get('applied'), already=cc.get('already'), skipped=cc.get('skipped'),
                                     relocated=cc.get('relocated'), error=cc.get('error'),
                                     masked_written=cc.get('masked_written'), masked_no_backup=cc.get('masked_no_backup'),
                                     apply_result=cc.get('apply_result'))
        d['backup'] = dict(dir=self.paths.backup, blobs=self.store.count(), bytes=self.store.total_bytes(),
                           captions_masked=os.path.exists(self.caption_backup_path))
        d['last_result'] = {k: v for k, v in res.items() if k not in ('game',)}
        if 'text' in d['last_result'] and isinstance(d['last_result']['text'], dict):
            d['last_result']['text'] = {k: v for k, v in d['last_result']['text'].items() if k != 'per_plan'}
        statefile.save_installed(self.paths, d)

    # ------------------------------------------------------------------ uninstall
    def _settle_table(self, table, extra=()):
        """after a run: keep rows whose result is there (and note how it begins, to find it after a game update) and rows
        that nobody can vouch for; forget the rest. extra: rows that are not in the table yet."""
        rows = {upgrade.key(r): r for r in list(extra) + list(table.rows.values())}
        st = self._survey(list(rows.values()))
        settled = {(k[0], k[1]) for k, v in st.items() if v in ('post', 'pre')}
        files = {}
        try:
            for k, r in rows.items():
                if st[k] == 'post':
                    if not r.get('pa'):
                        if r['cas'] not in files:
                            files[r['cas']] = open(self.cas_path(r['cas']), 'rb')
                        files[r['cas']].seek(r['off'])
                        r['pa'] = files[r['cas']].read(12).hex()
                    table.rows[k] = {x: v for x, v in r.items() if x not in ('was', 'a')}
                elif st[k] == 'pre' or (k[0], k[1]) in settled:
                    table.remove(k)
        finally:
            for f in files.values():
                f.close()

    def uninstall(self, components=COMPONENTS, dry_run=False, keep_backup=False, verified=False):
        """captions first, then text (dependents before BASE). Only locations that hold our result are restored.
        Places that are neither the original nor our result are counted ('unknown'); then the backup stays. verified=True:
        the user has just run the store's integrity check, so those places are the game's own and the backup may go."""
        t0 = time.time()
        components = tuple(components)
        self._open_log('uninstall')
        try:
            g = self.locate()
            self.log('제거: 게임 폴더 %s' % g.game_dir)
            probs = [p for p in self.check(write=not dry_run, components=()) if p.code not in ('no_text', 'no_captions', 'oodle')]
            if not dry_run and not any(p.code in ('admin', 'no_game') for p in probs):
                rels = [r['cas'] for r in self._known_rows()] if 'text' in components else []
                if 'captions' in components and self.wmx_path:
                    rels += self.caption_cas()
                probs += self._writable_problems(rels)
            self._raise_errors(probs)
            self._acquire_lock()
            if not dry_run:
                self.recover()
            res = dict(action=None, installer=INSTALLER_VERSION, game=g.as_dict(), components=list(components))
            # ---------------- captions
            if 'captions' in components:
                cc = dict(selected=True)
                res['captions'] = cc
                if not self.wmx_path:
                    inst = (statefile.load_installed(self.paths) or {}).get('components', {}).get('captions')
                    cc['missing_data'] = bool(inst and inst.get('installed'))
                    if cc['missing_data']:
                        self.log('주의: 자막 데이터(captions.wmx)가 없어 자막 표식은 되돌리지 못합니다.')
                elif self.wmx_engine() is None:
                    cc['error'] = '자막 표식 모듈 없음'
                elif dry_run:
                    _, sc = self._scan_captions()
                    cc.update(sc)
                    cc['to_revert'] = sc.get('post')
                else:
                    self.log('자막 표식을 되돌립니다.')
                    j = self.journal()
                    try:
                        eng = self.wmx_engine()
                        r = eng.revert(g.game_dir, self.wmx_path, j,
                                       progress=_progress_adapter(self.on_progress, 'captions_revert'),
                                       cancel=self.cancel, **self._engine_kw(eng.revert))
                        j.finish()
                        d = _cap_dict(r) if not isinstance(r, dict) else dict(r)
                        if d.get('cancelled'):
                            raise PatchCancelled('취소했습니다. 자막 표식 일부만 되돌렸을 수 있습니다. 다시 제거를 실행하세요.', res)
                        if d.get('verify_fail') or d.get('open_fail'):
                            cc['error'] = '자막 표식 되돌리기 확인 실패 %d곳, 파일 열기 실패 %d곳' % (
                                d.get('verify_fail') or 0, d.get('open_fail') or 0)
                        cc['revert_result'] = {k: v for k, v in d.items() if isinstance(v, (int, float, str, bool, type(None)))}
                        cc['reverted'] = _first_int(d, 'reverted', 'restored', 'written') or 0
                        cc['masked_written'] = _first_int(d, 'masked_written') or 0
                        cc['masked_no_backup'] = _first_int(d, 'masked_no_backup') or 0
                        inst = (statefile.load_installed(self.paths) or {}).get('components', {}).get('captions') or {}
                        other = _first_int(d.get('scan_summary') or {}, 'other') or 0
                        if other and not verified and (inst.get('installed') or self.version_match() is not False):
                            cc['unknown'] = other
                        if cc['masked_no_backup']:
                            self.log('주의: 자막 표식 %d곳은 백업이 없어 되돌리지 못했습니다.' % cc['masked_no_backup'])
                    except PatchCancelled:
                        raise
                    except Exception as ex:
                        j.abort_close()
                        try:
                            self.recover()
                        except PatchError:
                            pass
                        cc['error'] = '%s: %s' % (type(ex).__name__, ex)
                        self.log('자막 표식 되돌리기 실패: %s' % cc['error'])
                        if self.cancel.is_set():
                            raise PatchCancelled('취소했습니다. 자막 표식 일부만 되돌렸을 수 있습니다. 다시 제거를 실행하세요.', res)
            # ---------------- text
            if 'text' in components:
                res['text'] = self._uninstall_text(dry_run, verified)
            res['action'] = 'dry-run' if dry_run else 'uninstalled'
            res['secs'] = round(time.time() - t0, 1)
            res['message'] = report.judge_uninstall(res)
            if not dry_run:
                self._finish_uninstall(res, keep_backup)
            self.log('%s: %s' % (res['message']['title'], res['message']['text']))
            self.last_result = res
            return res
        finally:
            self.close()
            self._close_log()

    def _uninstall_text(self, dry_run, verified=False):
        table = statefile.TargetTable(self.paths)
        self._prepare_store()
        rows = self._known_rows(table)
        tc = dict(selected=True, rows=len(rows))
        if not rows:
            tc.update(restored=0, kept=0, no_backup=0, unknown=0)
            return tc
        cand, held, st, lost = self._look_up(rows)
        # who answers for a place that is neither original nor ours? Places we wrote always count; places that only the
        # patch data names count unless the game is another version (then other contents are normal there)
        ours = {(r['cas'], r['off']) for r in table.rows.values()}
        strict = not ours or self.version_match() is not False
        unknown = [loc for loc in lost if (loc in ours or strict) and os.path.exists(self.cas_path(loc[0]))]
        tc['unknown'] = 0 if verified else len(unknown)
        have = self._backup_have({r['pre'] for r in cand})
        keep, no_backup = self._keep_set([(r, upgrade.key(r)) for r in cand], have)
        restore = [r for r in cand if upgrade.key(r) not in keep]
        tc.update(post=len(cand), to_restore=len(restore), kept=len(keep) - no_backup, no_backup=no_backup,
                  moved=sum(1 for r in cand if r.get('was')))
        tc['restored'] = 0
        if dry_run:
            return tc

        def forget():
            self._settle_table(table, cand)
            mine = {upgrade.key(x) for x in cand}
            for k, r in list(table.rows.items()):
                if (k[0], k[1]) not in lost and k not in mine:
                    table.remove(k)                             # found elsewhere: its old position means nothing now
            if verified:
                for k in list(table.rows):
                    if (k[0], k[1]) in lost:
                        table.remove(k)
            table.save()
        if restore:
            self.log('글자 %d곳을 원본으로 되돌립니다. 끝날 때까지 끄지 마세요.' % len(restore))
            try:
                wrong = self._undo_rows(restore, [0], 'restore', on_stop=forget)
            except PatchCancelled as ex:
                ex.result = dict(text=tc)
                raise
            tc['restored'] = len(restore) - len(wrong)
            tc['verify_failed'] = len(wrong)
            if wrong:
                forget()
                raise PatchError('되돌린 뒤 확인에서 %d곳이 원본과 다릅니다. %s을 하세요.' % (len(wrong), report.INTEGRITY_HINT))
        forget()
        return tc

    def _finish_uninstall(self, res, keep_backup):
        d = statefile.load_installed(self.paths) or {}
        comps = d.setdefault('components', {})
        t = res.get('text') or {}
        c = res.get('captions') or {}
        text_left = len(statefile.TargetTable(self.paths))
        unknown = (t.get('unknown') or 0) + (c.get('unknown') or 0)
        if 'text' in res:
            comps['text'] = dict(installed=text_left > 0, left=text_left, unknown=t.get('unknown'))
        if 'captions' in res:
            cap_left = bool(c.get('missing_data') or c.get('error') or c.get('masked_no_backup') or c.get('unknown'))
            comps['captions'] = dict(installed=cap_left, error=c.get('error'), missing_data=c.get('missing_data'),
                                     masked_no_backup=c.get('masked_no_backup'))
            if not cap_left and not keep_backup and os.path.exists(self.caption_backup_path):
                os.remove(self.caption_backup_path)           # captions fully reverted: masked-row backup done
        if text_left == 0 and not unknown and not keep_backup and 'text' in res and \
                not statefile.others_need_backup(self.paths):
            self.store.remove()
        d['backup'] = dict(dir=self.paths.backup, blobs=self.store.count(), bytes=self.store.total_bytes(),
                           captions_masked=os.path.exists(self.caption_backup_path))
        any_left = any(v.get('installed') for v in comps.values() if isinstance(v, dict))
        d['status'] = 'partial' if any_left or unknown else 'uninstalled'
        if d['status'] == 'uninstalled':
            d['relocated'] = {}
        d['last_result'] = {k: v for k, v in res.items() if k != 'game'}
        statefile.save_installed(self.paths, d)

    # ------------------------------------------------------------------ record
    def make_record(self, result=None):
        """everything a support request needs: no file contents; account name and user folder are masked."""
        g = self.game.as_dict() if self.game else None
        return report.mask_all(dict(installer=INSTALLER_VERSION, time=time.strftime('%Y-%m-%d %H:%M:%S'), game=g,
                    patch=self.info(), result=result or self.last_result, detail=self.last_scan,
                    state=statefile.load_installed(self.paths)))

    def save_record(self, path, result=None):
        return report.save_record(path, self.make_record(result))
