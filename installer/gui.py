"""Madden NFL 27 한글패치 설치 프로그램 (tkinter, 창 하나).

실행:  python gui.py                       (패치 파일은 이 파일 옆 또는 out\\ 에서 찾음)
      MaddenKR_Setup.exe                  (PyInstaller 폴더형, 패치 파일은 exe 옆)
시험용(숨김) 옵션:
      --krp FILE --game-dir DIR --backup-dir DIR --work-dir DIR -j N
      --auto status|install|uninstall[,..]   확인 창 없이 순서대로 실행(각 작업 뒤 상태 다시 확인)
      --result-json FILE   --auto 결과 저장     --exit-when-done   --minimized   --allow-running

규칙: 설치·제거·상태 확인은 모두 작업 스레드에서 실행하고, 화면은 root.after로 큐를 읽어 갱신한다(화면 스레드를 막지 않음).
PyInstaller: 작업 병렬은 multiprocessing(spawn) → 진입점에서 multiprocessing.freeze_support()를 가장 먼저 호출."""
import multiprocessing
import os
import sys


class _Null:
    def write(self, s):
        return len(s)

    def flush(self):
        pass


# windowed exe: no console -> stdout/stderr are None (also in worker processes); keep libraries from crashing on print
if sys.stdout is None:
    sys.stdout = _Null()
if sys.stderr is None:
    sys.stderr = _Null()

GAME_BUILD = '26919752'
FALLBACK_VERSION = '0.1.0'
KRP_NAME = 'MaddenKR_%s_%s.krp' % (FALLBACK_VERSION, GAME_BUILD)
OVERALL_KO = {'original': '원본', 'installed': '설치됨', 'partial': '일부만 설치됨', 'interrupted': '중단됨',
              'unknown': '알 수 없음', 'unavailable': '확인 불가'}
OVERALL_NOTE = {'original': '한글패치가 없는 원래 영어판입니다.',
                'installed': '한글패치가 설치되어 있습니다.',
                'partial': '일부 구역만 한글입니다. [설치]로 나머지를 마저 설치하거나 [제거]로 되돌릴 수 있습니다.',
                'interrupted': '지난번 작업이 끝나지 않았습니다. [설치]는 이어서 끝내고, [제거]는 원래대로 되돌립니다.',
                'unknown': '원본도 한글판도 아닌 구역이 있습니다(다른 판·다른 모드·손상). Steam 무결성 확인이 필요합니다.',
                'unavailable': '게임 파일을 확인할 수 없습니다.'}
INTEGRITY_KO = ("Steam에서 [라이브러리 > Madden NFL 27 > 속성 > 설치된 파일 > 게임 파일 무결성 확인]을 실행하면 "
                "게임 파일이 원래 영어판으로 돌아갑니다.")
RISK_TEXT = ('비공식 팬 번역입니다(EA·EA SPORTS·NFL과 무관). 게임 데이터 파일을 고치므로 사용 책임은 본인에게 있습니다. '
             'Steam판 게임 판 %s 전용입니다. 문제가 생기면 [제거] 또는 Steam "게임 파일 무결성 확인"으로 되돌릴 수 있습니다.'
             % GAME_BUILD)
WRITING_STAGES = ('backup', 'write', 'check', 'restore')


def app_dir():
    if getattr(sys, 'frozen', False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))


def find_krp(arg=None):
    if arg:
        return os.path.abspath(arg)
    import glob
    d = app_dir()
    cands = [os.path.join(d, KRP_NAME)] + sorted(glob.glob(os.path.join(d, 'MaddenKR_*.krp')))
    if not getattr(sys, 'frozen', False):
        cands.append(os.path.join(d, 'out', KRP_NAME))
    for c in cands:
        if os.path.isfile(c):
            return c
    return None


def mb(n):
    return '%s MB' % format(int(round(n / 1e6)), ',')


def friendly_problem(pr, patch_build=GAME_BUILD, game_build=None):
    """Problem -> 화면용 한국어 문장"""
    if pr.code == 'build':
        return ('이 패치는 게임 판 %s 전용입니다. 지금 설치된 게임 판은 %s 입니다.\n'
                '새 게임 판용 한글패치가 나오면 그때 설치해 주세요. 게임이 업데이트된 뒤 일부만 한글로 남아 있다면 %s'
                % (patch_build, game_build or '다른 판', INTEGRITY_KO))
    if pr.code == 'cas_size':
        return '이 패치는 게임 판 %s 전용입니다. %s' % (patch_build, pr.text)
    if pr.code == 'admin':
        return ('관리자 권한이 없습니다. 게임이 Program Files 아래에 있어 관리자 권한이 필요합니다.\n'
                '이 프로그램을 마우스 오른쪽 버튼 > [관리자 권한으로 실행]으로 다시 실행해 주세요.')
    if pr.code == 'running':
        return '게임(Madden27.exe)이 실행 중입니다. 게임을 완전히 끈 뒤 다시 시도해 주세요.'
    return pr.text


def friendly_error(msg):
    """PatchError 문장에 안내를 덧붙인다(해시 불일치 → 아무것도 쓰지 않았음 + 무결성 확인)."""
    if '게임 판이 다릅니다' in msg:
        msg = '이 패치는 게임 판 %s 전용입니다.\n' % GAME_BUILD + msg
    if '기대한 값과 다릅니다' in msg:
        msg += ('\n\n게임 파일에는 아무것도 쓰지 않았습니다. %s 그 뒤 다시 설치해 보시고, 그래도 같으면 '
                '[기록 저장]으로 기록을 저장해 제작자에게 보내 주세요.' % INTEGRITY_KO)
    return msg


def space_estimate(p, states=None):
    """patcher._space_check와 같은 계산. -> dict(work, backup, work_dir, backup_dir)"""
    if states:
        todo = [i for i, s in states.items() if s == 'original']
    else:
        todo = list(p.byid)
    segs = sum(s[3] for s in p.krp.segments)
    streams = sum(p.byid[i]['len'] for i in todo)
    zop = sum(p.byid[i]['len'] for i in todo if p.byid[i]['m'] == 'bgfa') * 3
    work = segs + streams + zop + (64 << 20) if todo else 0
    try:
        backup = sum(p.byid[i]['len'] for i in todo if not p.store.has(i, p.byid[i]['pre']))
    except Exception:
        backup = streams
    return dict(work=work, backup=backup, work_dir=p.work_dir, backup_dir=p.backup_dir, todo=len(todo))


def parse_args(argv):
    import argparse
    ap = argparse.ArgumentParser(add_help=False)
    ap.add_argument('--krp')
    ap.add_argument('--game-dir')
    ap.add_argument('--backup-dir')
    ap.add_argument('--work-dir')
    ap.add_argument('-j', '--jobs', type=int)
    ap.add_argument('--auto', default='')
    ap.add_argument('--result-json')
    ap.add_argument('--exit-when-done', action='store_true')
    ap.add_argument('--minimized', action='store_true')
    ap.add_argument('--allow-running', action='store_true')
    a, _ = ap.parse_known_args(argv)
    return a


class App:
    def __init__(self, root, args):
        import queue
        import threading
        import tkinter as tk
        from tkinter import ttk, scrolledtext
        self.tk, self.ttk = tk, ttk
        self.root = root
        self.args = args
        self.q = queue.Queue()
        self.cancel = threading.Event()
        self.busy = None             # 'status' | 'precheck' | 'install' | 'uninstall'
        self.stage = None
        self.game_dir = args.game_dir
        self.krp_path = find_krp(args.krp)
        self.version = FALLBACK_VERSION
        self.last_status = None
        self.lines = []
        self.auto = [x.strip() for x in (args.auto or '').split(',') if x.strip()]    # remaining auto ops
        self.auto_mode = bool(self.auto)     # test mode: no dialogs at all
        self.auto_results = {'steps': []}
        self.auto_failed = False
        self.pending = None
        import time
        self.started = time.strftime('%Y-%m-%d %H:%M:%S')

        root.title('Madden NFL 27 한글패치 %s' % self.version)
        try:                                  # pixel sizes below are for 96 DPI; scale them on high-DPI screens
            k = max(1.0, root.winfo_fpixels('1i') / 96.0)
        except tk.TclError:
            k = 1.0
        self.k = k
        px = lambda n: int(round(n * self.k))
        root.geometry('%dx%d' % (px(800), px(660)))
        root.minsize(px(680), px(560))
        try:
            ttk.Style().theme_use('vista')
        except tk.TclError:
            pass
        font = ('Malgun Gothic', 10)
        root.option_add('*Font', font)
        pad = dict(padx=10, pady=4)

        top = ttk.Frame(root)
        top.pack(fill='x', **pad)
        self.title_lbl = ttk.Label(top, text='Madden NFL 27 한글패치 %s' % self.version, font=('Malgun Gothic', 14, 'bold'))
        self.title_lbl.pack(anchor='w')
        ttk.Label(top, text=RISK_TEXT, wraplength=px(760), foreground='#8a4b00', justify='left').pack(anchor='w', pady=(4, 0))

        info = ttk.LabelFrame(root, text='게임 정보')
        info.pack(fill='x', **pad)
        info.columnconfigure(1, weight=1)
        self.v = {}
        rows = [('dir', '게임 폴더'), ('build', '게임 판'), ('state', '현재 상태'), ('space', '필요한 빈 공간'), ('problems', '확인 사항')]
        for r, (k, label) in enumerate(rows):
            ttk.Label(info, text=label + ':').grid(row=r, column=0, sticky='nw', padx=(8, 6), pady=2)
            self.v[k] = tk.StringVar(value='확인 중…' if k != 'problems' else '')
            lbl = ttk.Label(info, textvariable=self.v[k], wraplength=px(540), justify='left')
            lbl.grid(row=r, column=1, sticky='w', pady=2)
            if k == 'problems':
                lbl.configure(foreground='#b00020')
        bf = ttk.Frame(info)
        bf.grid(row=0, column=2, rowspan=2, sticky='ne', padx=8, pady=2)
        self.b_folder = ttk.Button(bf, text='폴더 선택', command=self.on_folder)
        self.b_folder.pack(fill='x')
        self.b_refresh = ttk.Button(bf, text='다시 확인', command=self.refresh)
        self.b_refresh.pack(fill='x', pady=(4, 0))

        pf = ttk.Frame(root)
        pf.pack(fill='x', **pad)
        self.stage_var = tk.StringVar(value='')
        ttk.Label(pf, textvariable=self.stage_var).pack(anchor='w')
        self.bar = ttk.Progressbar(pf, mode='determinate', maximum=100)
        self.bar.pack(fill='x', pady=(2, 0))

        lf = ttk.LabelFrame(root, text='진행 기록')
        lf.pack(fill='both', expand=True, **pad)
        self.logbox = scrolledtext.ScrolledText(lf, height=12, wrap='word', state='disabled', font=('Malgun Gothic', 9))
        self.logbox.pack(fill='both', expand=True, padx=4, pady=4)

        bb = ttk.Frame(root)
        bb.pack(fill='x', padx=10, pady=(4, 10))
        self.b_install = ttk.Button(bb, text='설치', command=lambda: self.on_action('install'), width=12)
        self.b_uninstall = ttk.Button(bb, text='제거', command=lambda: self.on_action('uninstall'), width=12)
        self.b_save = ttk.Button(bb, text='기록 저장', command=self.on_save, width=12)
        self.b_close = ttk.Button(bb, text='닫기', command=self.on_close, width=12)
        self.b_install.pack(side='left')
        self.b_uninstall.pack(side='left', padx=6)
        self.b_close.pack(side='right')
        self.b_save.pack(side='right', padx=6)
        root.protocol('WM_DELETE_WINDOW', self.on_close)

        self.log('설치 프로그램 시작 (%s)' % self.started)
        if not self.krp_path:
            self.v['dir'].set('-')
            self.v['state'].set('-')
            self.fatal('패치 파일(%s)을 찾을 수 없습니다.\n설치 프로그램과 같은 폴더에 패치 파일이 있어야 합니다. '
                       '받은 압축 파일을 모두 푼 뒤 다시 실행해 주세요.' % KRP_NAME)
        self.set_buttons()
        root.after(80, self.pump)
        if self.krp_path:
            root.after(150, self.refresh)
        elif self.args.auto:
            root.after(150, lambda: self.auto_finish(True))

    # ------------------------------------------------------------------ helpers
    def ts(self):
        import time
        return time.strftime('%H:%M:%S')

    def log(self, text):
        for ln in str(text).splitlines() or ['']:
            line = '[%s] %s' % (self.ts(), ln)
            self.lines.append(line)
            self.logbox.configure(state='normal')
            self.logbox.insert('end', line + '\n')
            self.logbox.see('end')
            self.logbox.configure(state='disabled')

    def alert(self, kind, title, msg):
        self.log(('오류: ' if kind == 'error' else '') + msg)
        if self.auto_mode:
            return
        from tkinter import messagebox
        getattr(messagebox, {'error': 'showerror', 'warn': 'showwarning'}.get(kind, 'showinfo'))(title, msg, parent=self.root)

    def fatal(self, msg):
        self.alert('error', '한글패치', msg)

    def set_buttons(self):
        st = (self.last_status or {}).get('overall')
        idle = self.busy is None and bool(self.krp_path)
        can_inst = idle and st in ('original', 'partial', 'interrupted')
        can_un = idle and st in ('installed', 'partial', 'interrupted')
        self.b_install.configure(state='normal' if can_inst else 'disabled')
        self.b_uninstall.configure(state='normal' if can_un else 'disabled')
        self.b_folder.configure(state='normal' if idle else 'disabled')
        self.b_refresh.configure(state='normal' if idle else 'disabled')

    def make_patcher(self):
        from krpatch import Patcher
        put = self.q.put
        return Patcher(self.krp_path, game_dir=self.game_dir, backup_dir=self.args.backup_dir, work_dir=self.args.work_dir,
                       jobs=self.args.jobs, on_progress=lambda s, d, t: put(('progress', s, d, t)),
                       on_log=lambda text: put(('log', text)), allow_running=self.args.allow_running, cancel=self.cancel)

    def start(self, op, fn):
        import threading
        import traceback
        self.busy = op
        self.stage = None
        self.cancel.clear()
        self.set_buttons()

        def run():
            try:
                self.q.put(('done', op, fn()))
            except Exception as ex:      # noqa: BLE001 - every failure goes back to the UI thread
                from krpatch import PatchError
                if isinstance(ex, PatchError):
                    self.q.put(('error', op, str(ex), None))
                else:
                    self.q.put(('error', op, '예상하지 못한 오류가 났습니다: %s: %s' % (type(ex).__name__, ex), traceback.format_exc()))
        threading.Thread(target=run, name='krpatch-' + op, daemon=True).start()

    # ------------------------------------------------------------------ queue pump (UI thread)
    def pump(self):
        import queue
        try:
            for _ in range(500):
                msg = self.q.get_nowait()
                kind = msg[0]
                if kind == 'log':
                    self.log(msg[1])
                elif kind == 'progress':
                    self.on_progress(*msg[1:])
                elif kind == 'done':
                    self.on_done(msg[1], msg[2])
                elif kind == 'error':
                    self.on_error(msg[1], msg[2], msg[3])
        except queue.Empty:
            pass
        self.root.after(80, self.pump)

    def on_progress(self, stage, done, total):
        from krpatch import STAGES
        self.stage = stage
        pct = (done * 100.0 / total) if total else 100.0
        self.bar.configure(value=pct)
        self.stage_var.set('%s  %s / %s  (%d%%)' % (STAGES.get(stage, stage), format(done, ','), format(total, ','), pct))

    # ------------------------------------------------------------------ status
    def refresh(self):
        if self.busy or not self.krp_path:
            return
        self.v['state'].set('확인 중…')
        self.v['problems'].set('')

        def work():
            p = self.make_patcher()
            try:
                info = p.info()
                try:
                    p.locate()
                except Exception as ex:
                    return dict(info=info, not_found=str(ex), backup_dir=p.backup_dir)
                rep = p.status()
                rep['space'] = space_estimate(p, rep.get('states'))
                rep['free'] = {}
                from krpatch import sysinfo
                for k in ('work_dir', 'backup_dir'):
                    d = rep['space'][k]
                    try:
                        rep['free'][os.path.splitdrive(os.path.abspath(d))[0].upper() or d] = sysinfo.free_bytes(d)
                    except OSError:
                        pass
                return rep
            finally:
                p.close()
        self.start('status', work)

    def show_status(self, rep):
        self.last_status = rep
        info = rep['info']
        self.version = info['patch']
        self.root.title('Madden NFL 27 한글패치 %s' % self.version)
        self.title_lbl.configure(text='Madden NFL 27 한글패치 %s  (게임 판 %s 전용)' % (self.version, info['buildid']))
        if rep.get('not_found'):
            rep['overall'] = None
            self.v['dir'].set('찾지 못했습니다. [폴더 선택]으로 Madden NFL 27 게임 폴더를 지정해 주세요.')
            self.v['build'].set('-')
            self.v['state'].set('-')
            self.v['space'].set('-')
            self.v['problems'].set('Steam에서 Madden NFL 27 설치를 찾지 못했습니다. (Steam판만 지원합니다)')
            self.log('Steam에서 게임을 찾지 못했습니다.')
            return
        src = ' (Steam에서 찾음)' if rep.get('acf') and not self.game_dir else ''
        self.v['dir'].set(rep['game_dir'] + src)
        gb = rep.get('game_buildid')
        if gb is None:
            self.v['build'].set('확인 못 함 (Steam 앱 정보 없음) - 파일 해시로 확인합니다')
        elif str(gb) == info['buildid']:
            self.v['build'].set('%s (이 패치와 맞음)' % gb)
        else:
            self.v['build'].set('%s  ← 이 패치는 게임 판 %s 전용입니다' % (gb, info['buildid']))
        ov = rep['overall']
        c = rep.get('counts') or {}
        txt = OVERALL_KO.get(ov, ov)
        if c:
            txt += '  (원본 %s / 한글 %s / 알 수 없음 %s, 전체 %s곳)' % (format(c['original'], ','), format(c['installed'], ','),
                                                            format(c['unknown'], ','), format(info['writes'], ','))
        self.v['state'].set(txt + '\n' + OVERALL_NOTE.get(ov, ''))
        sp = rep.get('space')
        if sp and ov in ('original', 'partial', 'interrupted') and sp['todo']:
            tot = sp['work'] + sp['backup']
            free = ', '.join('%s 남은 공간 %s' % (d, mb(n)) for d, n in rep.get('free', {}).items())
            self.v['space'].set('설치에 약 %s (원본 백업 %s + 임시 %s, 임시는 설치 뒤 지움)\n%s' % (mb(tot), mb(sp['backup']), mb(sp['work']), free))
        elif ov == 'installed':
            self.v['space'].set('제거에는 추가 공간이 필요 없습니다. (원본 백업: %s, 백업 %s곳)' % (rep['backup_dir'], format(rep.get('backup', 0), ',')))
        else:
            self.v['space'].set('-')
        probs = [friendly_problem(pr, info['buildid'], gb) for pr in rep.get('problems', [])]
        self.v['problems'].set('\n'.join('• ' + t for t in probs))
        self.log('상태: %s%s' % (OVERALL_KO.get(ov, ov), ('  ' + txt.split('  ', 1)[1].split('\n')[0]) if c else ''))
        for t in probs:
            self.log('  확인 사항: ' + t.replace('\n', ' '))

    def on_folder(self):
        from tkinter import filedialog
        d = filedialog.askdirectory(parent=self.root, title='Madden NFL 27 게임 폴더 선택 (Madden27.exe가 있는 폴더)',
                                    initialdir=self.game_dir or (self.last_status or {}).get('game_dir') or 'C:\\')
        if not d:
            return
        d = os.path.normpath(d)
        if not os.path.isdir(os.path.join(d, 'Data')):
            self.alert('warn', '폴더 선택', '선택한 폴더에 Data 폴더가 없습니다. Madden NFL 27 게임 폴더(Madden27.exe가 있는 폴더)를 선택해 주세요.\n%s' % d)
        self.game_dir = d
        self.log('게임 폴더를 직접 지정했습니다: %s' % d)
        self.refresh()

    # ------------------------------------------------------------------ install / uninstall
    def on_action(self, op):
        if self.busy:
            return

        def pre():
            p = self.make_patcher()
            try:
                return [(pr.level, pr.code, friendly_problem(pr, p.buildid, p.locate().buildid))
                        for pr in p.check(write=True, need_oodle=(op == 'install'))]
            finally:
                p.close()
        self.pending = op
        self.start('precheck', pre)

    def after_precheck(self, problems):
        op = self.pending
        errs = [t for lv, _, t in problems if lv == 'error']
        for lv, _, t in problems:
            if lv == 'warn':
                self.log('주의: ' + t.replace('\n', ' '))
        if errs:
            self.auto_results.setdefault('precheck_errors', []).append(dict(op=op, errors=errs))
            self.alert('error', '%s할 수 없습니다' % ('설치' if op == 'install' else '제거'), '\n\n'.join(errs))
            self.auto_next(failed=True)
            return
        st = self.last_status or {}
        if not self.auto_mode:
            from tkinter import messagebox
            if op == 'install':
                sp = st.get('space') or {}
                msg = ('한글패치 %s 을(를) 설치할까요?\n\n'
                       '• 게임 폴더: %s\n'
                       '• 바뀌는 곳: %s곳 (바뀌는 부분의 원본은 자동 백업: %s)\n'
                       '• 필요한 공간: 약 %s\n'
                       '• 4~5분쯤 걸립니다(PC에 따라 다름). 끝날 때까지 게임·EA app을 켜지 말고 이 창을 닫지 마세요.\n\n'
                       '주의: 비공식 패치입니다. 장기 플레이(온라인 포함)에서 문제는 없었지만 EA가 제재하지 않는다고 보장할 수 없습니다. '
                       '사용에 따른 책임은 본인에게 있습니다.\n\n동의하고 설치할까요?'
                       % (self.version, st.get('game_dir'), format(sp.get('todo') or st['info']['writes'], ','),
                          st.get('backup_dir'), mb(sp.get('work', 0) + sp.get('backup', 0))))
                ok = messagebox.askyesno('설치 확인', msg, icon='warning', default='no', parent=self.root)
            else:
                msg = ('한글패치를 제거하고 원래 영어판으로 되돌릴까요?\n\n• 게임 폴더: %s\n• 백업: %s\n\n'
                       '끝날 때까지 이 창을 닫지 마세요.' % (st.get('game_dir'), st.get('backup_dir')))
                ok = messagebox.askyesno('제거 확인', msg, icon='question', parent=self.root)
            if not ok:
                self.log('취소했습니다.')
                return
        self.run_op(op)

    def run_op(self, op, jobs=None):
        def work():
            from concurrent.futures.process import BrokenProcessPool
            p = self.make_patcher()
            if jobs:
                p.jobs = jobs
            try:
                if op == 'install':
                    try:
                        return p.install()
                    except (BrokenProcessPool, OSError) as ex:
                        # worker processes could not start (elevation / blocked by security software): the build pool fails
                        # before anything is written, so retry once with a single in-process worker.
                        spawn_fail = isinstance(ex, BrokenProcessPool) or getattr(ex, 'winerror', None) in (5, 740, 1260)
                        if not spawn_fail or p.journal.load() or p.jobs == 1:
                            raise
                        self.q.put(('log', '작업 프로세스를 시작하지 못했습니다(%s). 한 개씩 다시 만듭니다(더 오래 걸립니다).' % ex))
                        p.close()
                        p2 = self.make_patcher()
                        p2.jobs = 1
                        try:
                            return p2.install()
                        finally:
                            p2.close()
                return p.uninstall()
            finally:
                p.close()
        self.log('== %s 시작 ==' % ('설치' if op == 'install' else '제거'))
        self.bar.configure(value=0)
        self.start(op, work)

    def on_done(self, op, res):
        self.busy = None
        if op == 'status':
            self.show_status(res)
            self.auto_results['steps'].append(dict(op='status', overall=res.get('overall'), counts=res.get('counts'),
                                                   problems=[(p.level, p.code) for p in res.get('problems', [])],
                                                   game_dir=res.get('game_dir'), game_buildid=res.get('game_buildid'),
                                                   backup=res.get('backup'), not_found=res.get('not_found'),
                                                   space=res.get('space')))
            self.set_buttons()
            self.auto_next()
            return
        if op == 'precheck':
            self.set_buttons()
            self.after_precheck(res)
            return
        self.stage_var.set('완료')
        self.bar.configure(value=100)
        self.auto_results['steps'].append(dict(op=op, ok=True, result=res))
        act = res.get('action')
        if op == 'install':
            text = {'installed': '설치를 마쳤습니다. 게임을 실행해 한글을 확인해 보세요.',
                    'resumed': '중단되었던 설치를 마저 끝냈습니다.',
                    'already': '이미 한글패치가 설치되어 있습니다.'}.get(act, '완료: %s' % act)
            if act == 'installed':
                text += '\n(바뀐 구역 %s곳을 모두 다시 읽어 확인했습니다, %.0f초)' % (format(res.get('regions', 0), ','), res.get('secs', 0))
        else:
            text = {'uninstalled': '제거를 마쳤습니다. 게임 파일이 원래 영어판과 같습니다.',
                    'already-original': '한글패치가 설치되어 있지 않습니다(이미 원본 상태).'}.get(act, '완료: %s' % act)
        self.log('== ' + text.replace('\n', ' ') + ' ==')
        self.alert('info', '완료', text)
        self.set_buttons()
        self.refresh()

    def on_error(self, op, msg, tb):
        self.busy = None
        if tb:
            self.lines.append(tb)
        if op == 'status':
            self.v['state'].set('확인 불가')
            self.auto_results['steps'].append(dict(op='status', ok=False, error=msg))
            self.last_status = None
            self.alert('error', '상태 확인 실패', friendly_error(msg))
            self.set_buttons()
            self.auto_next(failed=True)
            return
        self.stage_var.set('중단됨' if op != 'precheck' else '')
        self.auto_results['steps'].append(dict(op=op, ok=False, error=msg))
        self.alert('error', '%s 실패' % {'install': '설치', 'uninstall': '제거'}.get(op, '확인'), friendly_error(msg))
        self.set_buttons()
        if op in ('install', 'uninstall'):
            self.auto_failed = True
            self.refresh()
        else:
            self.auto_next(failed=True)

    # ------------------------------------------------------------------ auto (test) mode
    def auto_next(self, failed=False):
        if not self.auto_mode:
            return
        failed = failed or self.auto_failed
        if failed or not self.auto:
            self.auto_finish(failed)
            return
        op = self.auto.pop(0)
        if op == 'status':
            self.refresh()
        else:
            self.pending = op
            self.on_action(op)

    def auto_finish(self, failed):
        import json
        self.auto_results['failed'] = failed
        self.auto_results['remaining'] = list(self.auto)
        self.auto = []
        self.save_log(os.path.join(os.path.dirname(os.path.abspath(self.last_backup_dir())), 'MaddenKR_last_log.txt'))
        if self.args.result_json:
            with open(self.args.result_json, 'w', encoding='utf-8') as f:
                json.dump(self.auto_results, f, ensure_ascii=False, indent=1, default=str)
        if self.args.exit_when_done:
            self.root.after(200, self.root.destroy)

    def last_backup_dir(self):
        return (self.last_status or {}).get('backup_dir') or self.args.backup_dir or os.path.join(
            os.environ.get('LOCALAPPDATA') or os.path.expanduser('~'), 'MaddenKR', 'backup')

    # ------------------------------------------------------------------ log save / close
    def log_text(self):
        import platform
        from krpatch import sysinfo
        st = self.last_status or {}
        head = ['Madden NFL 27 한글패치 설치 프로그램 기록',
                '패치: %s / 게임 판 %s 전용' % (self.version, GAME_BUILD),
                '프로그램: %s%s' % (sys.executable if getattr(sys, 'frozen', False) else os.path.abspath(__file__),
                                  ' (exe)' if getattr(sys, 'frozen', False) else ''),
                '패치 파일: %s' % self.krp_path,
                'Windows: %s / CPU %s개 / 관리자 권한 %s / Python %s' % (platform.platform(), os.cpu_count(),
                                                                    '있음' if sysinfo.is_admin() else '없음', platform.python_version()),
                '게임 폴더: %s / 게임 판: %s / 상태: %s %s' % (st.get('game_dir'), st.get('game_buildid'), st.get('overall'), st.get('counts') or ''),
                '백업 폴더: %s' % st.get('backup_dir'),
                '-' * 60]
        text = '\n'.join(head + self.lines) + '\n'
        prof = os.environ.get('USERPROFILE')
        if prof and len(prof) > 3:           # do not put the Windows account name into a log that may be shared
            import re
            pat = re.escape(prof).replace(r'\\', r'[\\/]')   # match C:\Users\x and C:/Users/x
            text = re.sub(pat, '%USERPROFILE%', text, flags=re.I)
            user = os.path.basename(prof.rstrip('\\/'))
            if len(user) > 2:
                text = re.sub(r'(?<=[\\/])' + re.escape(user) + r'(?=[\\/])', '<사용자>', text, flags=re.I)
        return text

    def save_log(self, path):
        try:
            os.makedirs(os.path.dirname(path) or '.', exist_ok=True)
            with open(path, 'w', encoding='utf-8-sig', newline='\r\n') as f:
                f.write(self.log_text())
            return True
        except OSError:
            return False

    def on_save(self):
        import time
        from tkinter import filedialog
        desk = os.path.join(os.path.expanduser('~'), 'Desktop')
        path = filedialog.asksaveasfilename(parent=self.root, title='기록 저장', defaultextension='.txt',
                                            initialdir=desk if os.path.isdir(desk) else None,
                                            initialfile='MaddenKR_기록_%s.txt' % time.strftime('%Y%m%d_%H%M%S'),
                                            filetypes=[('텍스트 파일', '*.txt')])
        if not path:
            return
        if self.save_log(path):
            self.log('기록을 저장했습니다: %s' % path)
        else:
            self.alert('error', '기록 저장', '기록을 저장하지 못했습니다: %s' % path)

    def on_close(self):
        from tkinter import messagebox
        if self.busy in ('install', 'uninstall'):
            if self.stage in WRITING_STAGES:
                messagebox.showwarning('작업 중', '지금 게임 파일을 바꾸는 중이라 닫을 수 없습니다. 끝날 때까지 기다려 주세요.\n'
                                                '(전원이 꺼져도 다음에 실행하면 이어서 끝내거나 되돌립니다.)', parent=self.root)
                return
            if messagebox.askyesno('작업 취소', '작업을 취소할까요? 게임 파일은 바뀌지 않습니다.\n(진행 중인 계산이 끝날 때까지 잠깐 걸릴 수 있습니다.)',
                                   parent=self.root):
                self.cancel.set()
                self.log('취소를 요청했습니다…')
            return
        if self.busy in ('status', 'precheck'):
            self.cancel.set()
        self.save_log(os.path.join(os.path.dirname(os.path.abspath(self.last_backup_dir())), 'MaddenKR_last_log.txt'))
        self.root.destroy()


def main(argv=None):
    args = parse_args(sys.argv[1:] if argv is None else argv)
    if not getattr(sys, 'frozen', False):
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    try:                                  # sharp text on high-DPI screens
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass
    import tkinter as tk
    root = tk.Tk()
    if args.minimized:
        root.iconify()
    App(root, args)
    root.mainloop()
    return 0


if __name__ == '__main__':
    multiprocessing.freeze_support()
    sys.exit(main())
