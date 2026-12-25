r"""MaddenKR_Helper - tiny wait-for-game helper of the Madden NFL 27 Korean patch (v0.2).

No Qt, standard library only (a few MB of memory).  Every `poll_s` (3) seconds it looks for Madden27.exe; when the game
is up it starts the caption program (and the overlay when it is installed / enabled), and when the game has ended it
stops them again.  Only one helper runs per user session (mutex).

  MaddenKR_Helper.exe                  wait for the game (what the Windows start-up entry runs, with --background)
  MaddenKR_Helper.exe --launch-steam   also start the game through Steam (steam://rungameid/3940610), then wait
  MaddenKR_Helper.exe --hint           show "start the game, captions come up by themselves" once (non-Steam shortcut)
  MaddenKR_Helper.exe --register-startup [--exe PATH]   current-user Run key (installer calls this)
  MaddenKR_Helper.exe --unregister-startup               (uninstaller)
  MaddenKR_Helper.exe --check-startup                    exit code 0 = registered
  MaddenKR_Helper.exe --stop           ask a running helper to quit (it also stops the caption program and overlay)
  MaddenKR_Helper.exe --version

Files
  %LOCALAPPDATA%\MaddenKR\helper.json            optional settings (see DEFAULT_CONFIG; the installer may write it)
  %LOCALAPPDATA%\MaddenKR\state\installed.json   written by the installer; game_version is compared with the game's
                                                 <game>\__installer\installerdata.xml once per differing version
  %LOCALAPPDATA%\MaddenKR\state\helper_state.json   which version differences were already announced
  %LOCALAPPDATA%\MaddenKR\logs\helper.log        log
Default program locations (relative to this exe, installed layout <install>\helper\MaddenKR_Helper.exe):
  <install>\captions\MaddenKR_Captions.exe        <install>\overlay\*.exe (the overlay, when present)
"""
import ctypes
import glob
import json
import logging
import logging.handlers
import os
import re
import subprocess
import sys
import threading
import time
from ctypes import wintypes

sys.dont_write_bytecode = True
if not getattr(sys, 'frozen', False):      # source run: app_version.py is one folder up (the build bundles it)
    sys.path.insert(1, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app_version import VERSION  # noqa: E402
GAME_EXE = os.environ.get('MADDENKR_GAME_EXE') or 'Madden27.exe'      # env override: tests with a stand-in process only
STEAM_URL = 'steam://rungameid/3940610'
_TEST_TAG = os.environ.get('MADDENKR_TEST_TAG', '')                       # tests only: lets a test helper run beside a real one
MUTEX_NAME = r'Local\MaddenKR_Helper_v02' + _TEST_TAG
STOP_EVENT_NAME = r'Local\MaddenKR_Helper_v02_Stop' + _TEST_TAG
NOTICE_UPDATED = '게임이 업데이트됐습니다. 한글 패치 설치기를 다시 실행하세요.'

DEFAULT_CONFIG = {
    'poll_s': 3.0,                 # how often Madden27.exe is looked for
    'close_delay_s': 10.0,         # children are stopped this long after the game ended (they quit on their own too)
    'captions_enabled': True,
    'captions_exe': '',            # '' = <install>\captions\MaddenKR_Captions.exe
    'captions_args': [],
    'overlay_enabled': None,       # None = on when an overlay exe is found; True / False = forced
    'overlay_exe': '',             # '' = the single .exe found in <install>\overlay\ (MaddenKR_Overlay.exe first)
    'overlay_args': [],
    'max_restarts': 2,             # restarts of a child that crashed (exit code != 0) during one game session
}

_k = ctypes.WinDLL('kernel32', use_last_error=True)
_k.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
_k.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
_k.ProcessIdToSessionId.argtypes = [wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
_k.CloseHandle.argtypes = [wintypes.HANDLE]
_k.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
_k.CreateMutexW.restype = wintypes.HANDLE
_k.CreateEventW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR]
_k.CreateEventW.restype = wintypes.HANDLE
_k.OpenEventW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
_k.OpenEventW.restype = wintypes.HANDLE
_k.SetEvent.argtypes = [wintypes.HANDLE]
_k.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
_k.WaitForSingleObject.restype = wintypes.DWORD
_k.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
_k.OpenProcess.restype = wintypes.HANDLE
_k.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
log = logging.getLogger('helper')


class _Entry(ctypes.Structure):
    _fields_ = [('size', wintypes.DWORD), ('usage', wintypes.DWORD), ('pid', wintypes.DWORD),
                ('heap', ctypes.c_size_t), ('module', wintypes.DWORD), ('threads', wintypes.DWORD),
                ('parent', wintypes.DWORD), ('priority', wintypes.LONG), ('flags', wintypes.DWORD),
                ('exe', wintypes.WCHAR * 260)]


_k.Process32FirstW.argtypes = _k.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_Entry)]


def game_pids(exe=GAME_EXE):
    """PIDs of Madden27.exe in this Windows session (Toolhelp snapshot)."""
    me = wintypes.DWORD()
    _k.ProcessIdToSessionId(os.getpid(), ctypes.byref(me))
    snap = _k.CreateToolhelp32Snapshot(0x2, 0)
    if snap in (None, ctypes.c_void_p(-1).value):
        raise ctypes.WinError(ctypes.get_last_error())
    pids = set()
    try:
        e = _Entry()
        e.size = ctypes.sizeof(e)
        ok = _k.Process32FirstW(snap, ctypes.byref(e))
        while ok:
            if e.exe.lower() == exe.lower():
                sess = wintypes.DWORD()
                if _k.ProcessIdToSessionId(e.pid, ctypes.byref(sess)) and sess.value == me.value:
                    pids.add(e.pid)
            ok = _k.Process32NextW(snap, ctypes.byref(e))
    finally:
        _k.CloseHandle(snap)
    return pids


def process_path(pid):
    """Full image path of a process (needs only PROCESS_QUERY_LIMITED_INFORMATION), or None."""
    h = _k.OpenProcess(0x1000, False, pid)
    if not h:
        return None
    try:
        buf = ctypes.create_unicode_buffer(1024)
        n = wintypes.DWORD(len(buf))
        return buf.value if _k.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n)) else None
    finally:
        _k.CloseHandle(h)


# --------------------------------------------------------------------------------------------- locations
def local_appdata():
    return os.environ.get('LOCALAPPDATA') or os.path.join(os.path.expanduser('~'), 'AppData', 'Local')


def mk_dir():
    return os.environ.get('MADDENKR_DIR') or os.path.join(local_appdata(), 'MaddenKR')


def helper_dir():
    if getattr(sys, 'frozen', False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))


def install_root():
    """<install> for the layout <install>\\helper\\MaddenKR_Helper.exe (MADDENKR_INSTALL overrides)."""
    return os.environ.get('MADDENKR_INSTALL') or os.path.dirname(helper_dir())


def load_config():
    cfg = dict(DEFAULT_CONFIG)
    try:
        with open(os.path.join(mk_dir(), 'helper.json'), encoding='utf-8-sig') as f:
            user = json.load(f)
        if isinstance(user, dict):
            cfg.update({k: v for k, v in user.items() if k in DEFAULT_CONFIG})
    except (OSError, ValueError):
        pass
    root = install_root()
    if not cfg['captions_exe']:
        cfg['captions_exe'] = os.path.join(root, 'captions', 'MaddenKR_Captions.exe')
    if not cfg['overlay_exe']:
        found = sorted(glob.glob(os.path.join(root, 'overlay', '*.exe')))
        pref = [p for p in found if os.path.basename(p).lower() == 'maddenkr_overlay.exe']
        cfg['overlay_exe'] = pref[0] if pref else (found[0] if len(found) == 1 else '')
    if cfg['overlay_enabled'] is None:
        cfg['overlay_enabled'] = bool(cfg['overlay_exe'] and os.path.isfile(cfg['overlay_exe']))
    return cfg


def setup_logging():
    d = os.path.join(mk_dir(), 'logs')
    try:
        os.makedirs(d, exist_ok=True)
        h = logging.handlers.RotatingFileHandler(os.path.join(d, 'helper.log'), maxBytes=512 * 1024, backupCount=2,
                                                 encoding='utf-8')
    except OSError:
        h = logging.NullHandler()
    h.setFormatter(logging.Formatter('%(asctime)s %(message)s'))
    log.addHandler(h)
    log.setLevel(logging.INFO)


# --------------------------------------------------------------------------------------------- versions
def read_json(path):
    try:
        with open(path, encoding='utf-8-sig') as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def find_key(obj, key, depth=4):
    if depth < 0:
        return None
    if isinstance(obj, dict):
        if isinstance(obj.get(key), (str, int, float)):
            return str(obj[key])
        for v in obj.values():
            r = find_key(v, key, depth - 1)
            if r is not None:
                return r
    return None


def installed_game_version():
    d = read_json(os.path.join(mk_dir(), 'state', 'installed.json'))
    return find_key(d, 'game_version') if d else None


def running_game_version(pid):
    """gameVersion from <game folder>\\__installer\\installerdata.xml of the running game (None if not readable)."""
    exe = process_path(pid)
    if not exe:
        return None
    p = os.path.join(os.path.dirname(exe), '__installer', 'installerdata.xml')
    try:
        with open(p, encoding='utf-8', errors='replace') as f:
            text = f.read(65536)
    except OSError:
        return None
    m = re.search(r'<gameVersion\s+version="([^"]+)"', text)
    return m.group(1) if m else None


def version_notice_needed():
    """-> (needed, installed, running).  Needs both versions; announced once per differing running version."""
    inst = installed_game_version()
    if not inst:
        return False, inst, None
    pids = game_pids()
    run = running_game_version(min(pids)) if pids else None
    if not run or run == inst:
        return False, inst, run
    sp = os.path.join(mk_dir(), 'state', 'helper_state.json')
    st = read_json(sp) or {}
    if st.get('notified_running_version') == run and st.get('notified_installed_version') == inst:
        return False, inst, run
    try:
        os.makedirs(os.path.dirname(sp), exist_ok=True)
        st.update(notified_running_version=run, notified_installed_version=inst)
        with open(sp, 'w', encoding='utf-8') as f:
            json.dump(st, f, ensure_ascii=False, indent=1)
    except OSError:
        pass
    return True, inst, run


# --------------------------------------------------------------------------------------------- UI helpers
def message_box(text, title='매든 한글 패치'):
    """Non-blocking message box (own thread); topmost, OK only."""
    def run():
        try:
            ctypes.windll.user32.MessageBoxW(None, text, title, 0x40 | 0x40000)    # MB_ICONINFORMATION | MB_TOPMOST
        except Exception:  # noqa: BLE001
            log.exception('message box failed')
    threading.Thread(target=run, daemon=True).start()


def fix_std_streams():
    if sys.stdout is None:
        sys.stdout = open(os.devnull, 'w')
    if sys.stderr is None:
        sys.stderr = open(os.devnull, 'w')


# --------------------------------------------------------------------------------------------- children
class Child:
    def __init__(self, name, exe, args, cwd=None):
        self.name, self.exe, self.args, self.cwd = name, exe, list(args), cwd
        self.proc = None
        self.restarts = 0
        self.done_for_session = False          # exited on its own with code 0 (e.g. user quit): not started again
        self.next_try = 0.0

    def alive(self):
        return self.proc is not None and self.proc.poll() is None

    def start(self, extra=()):
        if not os.path.isfile(self.exe):
            log.info('%s: %s not found; skipped', self.name, self.exe)
            self.done_for_session = True
            return False
        cmd = [self.exe] + self.args + list(extra)
        env = dict(os.environ)
        env.pop('_MEIPASS2', None)
        env['PYINSTALLER_RESET_ENVIRONMENT'] = '1'
        try:
            self.proc = subprocess.Popen(cmd, cwd=self.cwd or os.path.dirname(self.exe), env=env,
                                         creationflags=0x08000000,       # CREATE_NO_WINDOW
                                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            log.info('%s started (pid %s): %s', self.name, self.proc.pid, ' '.join(cmd))
            return True
        except OSError:
            log.exception('%s: start failed', self.name)
            self.done_for_session = True
            return False

    def stop(self, wait_s=3.0, quiet=False):
        if self.proc is None:
            if not quiet:
                log.info('%s: nothing to stop (not running: %s)', self.name,
                     'never started' if not self.restarts and not self.done_for_session else 'already ended earlier')
            return
        if self.proc.poll() is None:
            log.info('%s: stopping (pid %s)', self.name, self.proc.pid)
            try:
                self.proc.terminate()
                self.proc.wait(wait_s)
                log.info('%s: stopped (exit code %s)', self.name, self.proc.poll())
            except (OSError, subprocess.TimeoutExpired):
                log.info('%s: stop requested, still running after %.1f s', self.name, wait_s)
        else:
            log.info('%s: already ended on its own (exit code %s, pid %s); nothing to stop', self.name,
                     self.proc.returncode, self.proc.pid)
        self.proc = None

    def reset(self):
        self.restarts, self.done_for_session, self.next_try = 0, False, 0.0


def run_loop(cfg, stop_handle, launch_hint=None):
    poll = max(0.5, float(cfg['poll_s']))
    captions = Child('captions', cfg['captions_exe'], cfg['captions_args']) if cfg['captions_enabled'] else None
    overlay = Child('overlay', cfg['overlay_exe'], cfg['overlay_args']) if cfg['overlay_enabled'] and cfg['overlay_exe'] else None
    kids = [c for c in (captions, overlay) if c]
    log.info('waiting for %s (poll %.1fs; captions %s; overlay %s)', GAME_EXE, poll,
             captions.exe if captions else 'off', overlay.exe if overlay else 'off')
    game_pid, gone_at, notice = None, None, None
    while True:
        # the wait doubles as the stop-request check
        if _k.WaitForSingleObject(stop_handle, int(poll * 1000)) == 0:
            log.info('stop requested')
            break
        try:
            pids = game_pids()
        except OSError:
            log.exception('process scan failed')
            continue
        if pids:
            gone_at = None
            if game_pid is None or game_pid not in pids:
                game_pid = min(pids)
                log.info('%s up (pid %s)', GAME_EXE, game_pid)
                for c in kids:
                    c.stop(0.5, quiet=True)
                    c.reset()
                notice = None
                try:
                    need, inst, run = version_notice_needed()
                    if need:
                        notice = NOTICE_UPDATED
                        log.info('game version %s differs from the installed patch (%s): announcing once', run, inst)
                except Exception:  # noqa: BLE001
                    log.exception('version check failed')
            now = time.monotonic()
            for c in kids:
                if c.done_for_session or c.alive():
                    continue
                if c.proc is not None:                       # it exited on its own
                    code = c.proc.returncode
                    c.proc = None
                    log.info('%s exited (%s)', c.name, code)
                    if code == 0 or c.restarts >= int(cfg['max_restarts']):
                        c.done_for_session = True            # quit by the user (or crashing again and again)
                    else:
                        c.restarts += 1
                        c.next_try = now + 5
                    continue
                if now < c.next_try:
                    continue
                if c is captions:
                    extra = ['--game-pid', str(game_pid)]
                    if notice:
                        extra += ['--notice', notice]
                        notice = None
                    c.start(extra)
                else:
                    c.start()
            if notice and (captions is None or captions.done_for_session):
                message_box(notice)
                notice = None
        else:
            if game_pid is not None:
                gone_at = gone_at or time.monotonic()
                if time.monotonic() - gone_at >= float(cfg['close_delay_s']):
                    log.info('%s ended; stopping children', GAME_EXE)
                    for c in kids:
                        c.stop()
                    game_pid, gone_at = None, None
    for c in kids:
        c.stop()


# --------------------------------------------------------------------------------------------- entry
def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    fix_std_streams()
    if '--version' in argv:
        print(VERSION, flush=True)
        return 0
    here = os.path.dirname(os.path.abspath(__file__))
    sys.path.insert(0, here)
    import startup
    if '--register-startup' in argv:
        exe = None
        if '--exe' in argv:
            exe = argv[argv.index('--exe') + 1]
        try:
            startup.register_startup(exe)
            return 0
        except (OSError, ValueError):
            return 1
    if '--unregister-startup' in argv:
        startup.unregister_startup()
        return 0
    if '--check-startup' in argv:
        return 0 if startup.is_registered() else 1
    if '--stop' in argv:
        h = _k.OpenEventW(0x00100002, False, STOP_EVENT_NAME)       # SYNCHRONIZE | EVENT_MODIFY_STATE
        if not h:
            return 0                                                 # not running
        _k.SetEvent(h)
        _k.CloseHandle(h)
        for _ in range(100):                                         # wait until the mutex is gone (<= 10 s)
            m = _k.CreateMutexW(None, False, MUTEX_NAME)
            busy = ctypes.get_last_error() == 183
            _k.CloseHandle(m)
            if not busy:
                return 0
            time.sleep(0.1)
        return 1
    setup_logging()
    log.info('MaddenKR_Helper %s start: %s', VERSION, ' '.join(argv))
    if '--launch-steam' in argv:
        try:
            if not game_pids():
                os.startfile(STEAM_URL)
                log.info('Steam launch requested: %s', STEAM_URL)
        except OSError:
            log.exception('Steam launch failed')
            message_box('Steam으로 게임을 시작하지 못했습니다. 게임을 직접 실행해 주세요. 게임이 켜지면 자막이 자동으로 뜹니다.')
    elif '--hint' in argv:
        message_box('게임을 실행해 주세요. 게임이 켜지면 한글 자막이 자동으로 뜹니다.\n(이 창은 닫으셔도 됩니다.)')
    mutex = _k.CreateMutexW(None, False, MUTEX_NAME)
    if ctypes.get_last_error() == 183:
        log.info('already running; exiting')
        return 0
    stop = _k.CreateEventW(None, True, False, STOP_EVENT_NAME)
    try:
        run_loop(load_config(), stop)
    except Exception:  # noqa: BLE001
        log.exception('helper crashed')
        return 1
    finally:
        _k.CloseHandle(stop)
        _k.CloseHandle(mutex)
    return 0


if __name__ == '__main__':
    sys.exit(main())
