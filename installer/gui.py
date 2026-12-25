"""Madden NFL 27 한글 패치 v0.2 설치 프로그램 (tkinter, 창 하나에 화면 여러 장).

실행:  python gui.py --data <data 폴더>         (개발 실행)
      MaddenKR_Setup.exe                        (PyInstaller 폴더형, 자기 옆 data\\ 를 읽음)

화면: 시작(게임 폴더·버전·경고) → 구성 요소 → 훑기 결과 → 진행(취소) → 결과(기록 저장·자막 시험)
      시작 → 제거(원본으로 되돌리기, 설정·기록 삭제 여부) → 진행 → 결과

설치 마무리(설계 4-4의 7단계, 이 파일이 함):
  %LOCALAPPDATA%\\Programs\\MaddenKR\\  captions\\ helper\\ (선택) overlay\\ setup\\(설치기 사본 + data\\text.krp·captions.wmx)
  자막 글꼴(W1 install 안에서 fontchain.make_caption_font), installed.json의 game_version, 도우미 --stop 먼저,
  시작 등록(HKCU Run, W4 startup.py), 바탕화면 바로가기(KNOWNFOLDERID 셸 API), 오버레이 --check-ocr 안내.
  시작 메뉴 바로가기는 만들지 않는다(예전 시험판이 만든 것은 있으면 지움).
  설치 전에 도우미가 켜져 있었거나 자동 대기를 골랐으면 끝난 뒤(취소·실패 포함) 일반 사용자 권한으로 다시 켠다
  (관리자 권한 그대로 띄우지 않음: 탐색기를 거쳐 실행).

시험용(숨김) 옵션:
  --data DIR --game-dir DIR --no-autodetect -j N --allow-running
  --auto install,uninstall   확인 창 없이 화면을 차례로 넘김     --auto-components text,captions,overlay
  --auto-no-startup --auto-no-shortcut --auto-purge --auto-test-caption
  --shots DIR (화면마다 PNG)  --result-json FILE  --exit-when-done

규칙: 무거운 일은 모두 작업 스레드에서, 화면은 root.after로 큐를 읽어 갱신. 진입점에서 multiprocessing.freeze_support() 먼저."""
import multiprocessing
import os
import sys

APP_VERSION = '0.2.2'           # 버전은 이 한 줄에서만 바꾼다 (MaddenKR_Setup.spec·build_release.py가 이 줄을 읽음)
APP_TITLE = 'Madden NFL 27 한글 패치'
REPO_URL = 'https://github.com/storm4158/madden27-korean-patch'
PROG_DIRNAME = 'MaddenKR'
SHORTCUT_NAME = '매든 한글'
STARTMENU_NAME = '매든 한글 패치 설치·제거'      # 만들지 않음: 예전 시험판 흔적을 지울 때만 씀
CAPTION_FONT_NAME = 'seolsans_bold_named.ttf'
CAPTIONS_ZIP = 'captions_app.zip'
OVERLAY_ZIP = 'overlay_app.zip'
CREATE_NO_WINDOW = 0x08000000
DETACHED_PROCESS = 0x00000008
FOLDERID_DESKTOP = '{B4BFCC3A-DB2C-424C-B029-7FE99A87C641}'
FOLDERID_PROGRAMS = '{A77F5D77-2E2B-44C3-A6A2-ABA601054A51}'   # 시작 메뉴\프로그램 (현재 사용자)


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

INTEGRITY_HOWTO = ('스팀: 라이브러리 > Madden NFL 27 > 속성 > 설치된 파일 > [게임 파일 무결성 확인]\n'
                   '에픽: 라이브러리 > Madden NFL 27 > … > 관리 > [확인]   EA 앱: 내 컬렉션 > Madden NFL 27 > … > [복구]')
WARN_01 = ('0.2.0·0.2.1 위에는 그대로 설치하면 됩니다. 0.1을 설치했었다면 먼저 스팀/에픽(EA 앱) 무결성 검사를 하세요. 0.1이 바꾼 곳은 원본이 아니라서 '
           '이 설치기가 건너뜁니다(되돌리지 않음). 무결성 검사로 원본을 만든 뒤 설치하면 전부 한글이 됩니다.')
RISK_TEXT = ('비공식 팬 번역입니다(EA·EA SPORTS·NFL과 무관). 게임 데이터 파일을 고치므로 사용 책임은 본인에게 있습니다. '
             '시험한 원본과 바이트까지 같은 곳만 바꾸고, 나머지는 건드리지 않습니다.')
OVERLAY_DESC = ('얼티밋 팀·퀘스트처럼 EA 서버에서 내려오는 영어 글자는 게임 파일에 없어서 패치로 바꿀 수 없습니다. '
                '오버레이는 이런 글자를 화면에서 읽어 한글로 덮어 보여 줍니다. 실험적 기능이라 일부는 늦게 뜨거나 '
                '덮이지 않을 수 있습니다.\n'
                'Windows 영어 글자 인식(OCR)이 필요합니다. 없으면 설치가 끝난 뒤 설치 방법을 안내합니다.')
OVERLAY_KEYS = ('게임 중 Ctrl+Alt+K로 켜고 끌 수 있습니다. 원하지 않으면 체크를 해제하세요. '
                '나중에 설치기를 다시 실행해 추가하거나 뺄 수 있습니다.')
OCR_HOWTO = ('설치 방법(한 번만, 인터넷 필요): Windows 설정 → 시간 및 언어 → 언어 및 지역 → [언어 추가] → '
             'English (United States). 표시 언어는 바꾸지 않아도 됩니다.\n'
             '(또는 관리자 PowerShell: Add-WindowsCapability -Online -Name "Language.OCR~~~en-US~0.0.1.0")')
OCR_TEXT = {
    0: '영어 문자 인식(OCR) 확인됨.',
    10: '이 PC에는 Windows 영어 문자 인식(OCR)이 설치돼 있지 않습니다. 그래도 오버레이는 켜지지만 한글로 바뀌는 문구가 크게 줄어듭니다.',
    11: '이 PC에는 Windows 문자 인식(OCR) 엔진이 하나도 없습니다. 영어 언어 팩을 설치해야 오버레이가 동작합니다.',
    12: 'Windows 문자 인식(OCR)을 확인하지 못했습니다. 오버레이가 동작하지 않으면 영어 언어 팩을 설치해 보세요.',
}
SKIP_KO = {'other': '원본이 아님(이전 패치 흔적·게임 업데이트·손상)', 'bundle': '짝 데이터가 맞지 않음(묶음 전체 건너뜀)',
           'requires': '선행 조건(기반 글꼴·바닥 글꼴) 불충족', 'build': '이 PC에서 만든 결과가 시험한 결과와 다름',
           'alias': '사본 자리의 원본을 건너뜀',
           'old': '이전 판의 한글을 그대로 둠(원본 백업이 없거나 새 데이터를 쓸 수 없음)'}
EXTRA_STAGES = {'stop': '대기 프로그램 끄기', 'programs': '프로그램 설치', 'copy': '설치기 사본 만들기',
                'finish': '마무리', 'helper': '대기 프로그램 켜기', 'remove': '프로그램 지우기', 'prep': '준비'}
WRITING_STAGES = ('backup', 'undo', 'write', 'check', 'captions', 'captions_revert', 'restore')


# ====================================================================== paths / environment
def app_dir():
    if getattr(sys, 'frozen', False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))


def local_appdata():
    return os.environ.get('LOCALAPPDATA') or os.path.join(os.path.expanduser('~'), 'AppData', 'Local')


def prog_root():
    """%LOCALAPPDATA%\\Programs\\MaddenKR (프로그램 폴더: 실행 중엔 아무것도 쓰지 않음)"""
    return os.path.join(local_appdata(), 'Programs', PROG_DIRNAME)


def user_root():
    """%LOCALAPPDATA%\\MaddenKR (설정·기록·백업, W1 statefile과 같음)"""
    return os.path.join(local_appdata(), 'MaddenKR')


def same_path(a, b):
    try:
        return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))
    except (TypeError, ValueError):
        return False


def running_from_install():
    """installed copy at %LOCALAPPDATA%\\Programs\\MaddenKR\\setup\\ ?"""
    return same_path(app_dir(), os.path.join(prog_root(), 'setup'))


def is_admin():
    try:
        import ctypes
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def other_user():
    """UAC를 다른 계정의 암호로 승인했는지: 이 프로그램의 사용자와 지금 Windows에 로그인한 사용자가 다르면 True.
    알 수 없으면 None. (이름은 기록에 남기지 않는다)"""
    try:
        import ctypes
        from ctypes import wintypes
        sec = ctypes.WinDLL('secur32')
        buf = ctypes.create_unicode_buffer(512)
        n = wintypes.ULONG(512)
        if not sec.GetUserNameExW(2, buf, ctypes.byref(n)):          # NameSamCompatible: DOMAIN\\user
            return None
        me = buf.value
        wts = ctypes.WinDLL('wtsapi32')
        wts.WTSQuerySessionInformationW.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.c_int,
                                                    ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(wintypes.DWORD)]
        wts.WTSFreeMemory.argtypes = [ctypes.c_void_p]

        def q(cls):
            p, ln = ctypes.c_void_p(), wintypes.DWORD()
            if not wts.WTSQuerySessionInformationW(None, 0xFFFFFFFF, cls, ctypes.byref(p), ctypes.byref(ln)):
                return ''
            try:
                return ctypes.wstring_at(p.value) if p.value else ''
            finally:
                wts.WTSFreeMemory(p)
        user, dom = q(5), q(7)                                       # WTSUserName, WTSDomainName
        if not user or not me:
            return None
        return me.lower() != ('%s\\%s' % (dom, user)).lower()
    except Exception:      # noqa: BLE001
        return None


OTHER_USER_TEXT = ('지금 로그인한 Windows 계정과 다른 계정(관리자)으로 이 설치기가 실행됐습니다.\n\n'
                   '이대로 설치하면 게임 글자는 한글이 되지만, 자막·오버레이 프로그램과 바탕화면 바로가기, 자동 대기, 원본 백업이 '
                   '모두 그 관리자 계정에 들어가서 지금 계정에서는 자막과 오버레이가 뜨지 않습니다. 제거도 같은 관리자 계정으로 해야 합니다.\n\n'
                   '권하는 방법: 관리자 계정으로 Windows에 로그인해서 설치하거나, 지금 계정을 잠시 관리자로 바꾼 뒤 다시 실행하세요.')


def mb(n):
    return '%s MB' % format(int(round((n or 0) / 1e6)), ',')


def fmt(n):
    return format(int(n or 0), ',')


def known_folder(guid_str):
    """SHGetKnownFolderPath(FOLDERID_*) -> path (OneDrive로 옮겨진 바탕화면도 맞게 나옴) or None"""
    try:
        import ctypes
        import uuid
        from ctypes import wintypes

        class GUID(ctypes.Structure):
            _fields_ = [('Data1', ctypes.c_uint32), ('Data2', ctypes.c_uint16), ('Data3', ctypes.c_uint16),
                        ('Data4', ctypes.c_ubyte * 8)]
        u = uuid.UUID(guid_str)
        g = GUID(u.fields[0], u.fields[1], u.fields[2], (ctypes.c_ubyte * 8)(*u.bytes[8:]))
        fn = ctypes.windll.shell32.SHGetKnownFolderPath
        fn.argtypes = [ctypes.POINTER(GUID), wintypes.DWORD, wintypes.HANDLE, ctypes.POINTER(ctypes.c_void_p)]
        fn.restype = ctypes.c_long
        p = ctypes.c_void_p()
        if fn(ctypes.byref(g), 0, None, ctypes.byref(p)) != 0 or not p.value:
            return None
        try:
            return ctypes.wstring_at(p.value)
        finally:
            ctypes.windll.ole32.CoTaskMemFree.argtypes = [ctypes.c_void_p]
            ctypes.windll.ole32.CoTaskMemFree(p)
    except Exception:
        return None


def desktop_dir():
    return known_folder(FOLDERID_DESKTOP) or os.path.join(os.path.expanduser('~'), 'Desktop')


def startmenu_dir():
    return known_folder(FOLDERID_PROGRAMS)


def remove_legacy_startmenu():
    """예전 시험판이 만든 시작 메뉴 바로가기가 있으면 지움 -> 지운 경로 or None (새로 만들지는 않음)."""
    sm = startmenu_dir()
    lnk = os.path.join(sm, STARTMENU_NAME + '.lnk') if sm else None
    if lnk and os.path.exists(lnk):
        try:
            os.remove(lnk)
            return lnk
        except OSError:
            pass
    return None


def make_shortcut(lnk, target, args='', workdir='', desc='', icon=None):
    """IShellLinkW + IPersistFile (COM, ctypes only)."""
    import ctypes
    import uuid
    from ctypes import wintypes, POINTER, byref, c_void_p

    class GUID(ctypes.Structure):
        _fields_ = [('Data1', ctypes.c_uint32), ('Data2', ctypes.c_uint16), ('Data3', ctypes.c_uint16),
                    ('Data4', ctypes.c_ubyte * 8)]

    def guid(s):
        u = uuid.UUID(s)
        return GUID(u.fields[0], u.fields[1], u.fields[2], (ctypes.c_ubyte * 8)(*u.bytes[8:]))

    def method(obj, index, *argtypes):
        vtbl = ctypes.cast(obj, POINTER(POINTER(c_void_p)))[0]
        proto = ctypes.WINFUNCTYPE(ctypes.HRESULT, c_void_p, *argtypes)
        f = proto(vtbl[index])
        return lambda *a: f(obj, *a)

    def release(obj):
        vtbl = ctypes.cast(obj, POINTER(POINTER(c_void_p)))[0]
        ctypes.WINFUNCTYPE(ctypes.c_ulong, c_void_p)(vtbl[2])(obj)

    ole32 = ctypes.windll.ole32
    ole32.CoInitializeEx.argtypes = [c_void_p, wintypes.DWORD]
    ole32.CoCreateInstance.argtypes = [POINTER(GUID), c_void_p, wintypes.DWORD, POINTER(GUID), POINTER(c_void_p)]
    ole32.CoCreateInstance.restype = ctypes.HRESULT
    hr_init = ole32.CoInitializeEx(None, 2)          # COINIT_APARTMENTTHREADED (S_FALSE when already)
    psl = c_void_p()
    ppf = c_void_p()
    try:
        ole32.CoCreateInstance(byref(guid('{00021401-0000-0000-C000-000000000046}')), None, 1,
                               byref(guid('{000214F9-0000-0000-C000-000000000046}')), byref(psl))
        method(psl, 20, wintypes.LPCWSTR)(target)                     # SetPath
        method(psl, 11, wintypes.LPCWSTR)(args or '')                 # SetArguments
        method(psl, 9, wintypes.LPCWSTR)(workdir or os.path.dirname(target))   # SetWorkingDirectory
        method(psl, 7, wintypes.LPCWSTR)(desc or '')                  # SetDescription
        method(psl, 17, wintypes.LPCWSTR, ctypes.c_int)(icon or target, 0)      # SetIconLocation
        method(psl, 0, POINTER(GUID), POINTER(c_void_p))(byref(guid('{0000010B-0000-0000-C000-000000000046}')),
                                                         byref(ppf))  # QueryInterface(IPersistFile)
        os.makedirs(os.path.dirname(lnk), exist_ok=True)
        method(ppf, 6, wintypes.LPCWSTR, wintypes.BOOL)(lnk, True)   # Save
    finally:
        if ppf.value:
            release(ppf)
        if psl.value:
            release(psl)
        if hr_init in (0, 1):
            ole32.CoUninitialize()
    return lnk


def clean_env():
    env = dict(os.environ)
    env.pop('__COMPAT_LAYER', None)          # test launches (RunAsInvoker) must not leak into children
    return env


TEMP_LNKS = []


def launch_unelevated(exe, args=(), log=None):
    """start a program with normal user rights. Not elevated: plain start. Elevated: through Explorer (a temporary
    shortcut opened by the desktop shell runs with the shell's normal token)."""
    import subprocess
    import tempfile
    if not is_admin():
        subprocess.Popen([exe] + list(args), cwd=os.path.dirname(exe), env=clean_env(), close_fds=True,
                         creationflags=DETACHED_PROCESS)
        return 'direct'
    import subprocess as sp
    lnk = os.path.join(tempfile.gettempdir(), 'MaddenKR_launch_%d_%d.lnk' % (os.getpid(), len(TEMP_LNKS)))
    make_shortcut(lnk, exe, ' '.join(args), os.path.dirname(exe))
    windir = os.environ.get('WINDIR', r'C:\Windows')
    sp.Popen([os.path.join(windir, 'explorer.exe'), lnk], close_fds=True)
    TEMP_LNKS.append(lnk)
    return 'explorer'


OUR_EXES = ('maddenkr_captions.exe', 'maddenkr_helper.exe', 'maddenkr_overlay.exe')


def our_programs(folder, act=None):
    """our own programs (by exe name AND path inside folder) that are running -> [exe name]. act(kernel32, handle) is
    called for each. Other copies elsewhere are not touched."""
    import ctypes
    from ctypes import wintypes
    k = ctypes.WinDLL('kernel32', use_last_error=True)

    class PE(ctypes.Structure):
        _fields_ = [('dwSize', wintypes.DWORD), ('cntUsage', wintypes.DWORD), ('th32ProcessID', wintypes.DWORD),
                    ('th32DefaultHeapID', ctypes.c_size_t), ('th32ModuleID', wintypes.DWORD),
                    ('cntThreads', wintypes.DWORD), ('th32ParentProcessID', wintypes.DWORD),
                    ('pcPriClassBase', ctypes.c_long), ('dwFlags', wintypes.DWORD), ('szExeFile', ctypes.c_wchar * 260)]
    k.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    k.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    k.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PE)]
    k.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PE)]
    k.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k.OpenProcess.restype = wintypes.HANDLE
    k.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                                             ctypes.POINTER(wintypes.DWORD)]
    k.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
    k.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    k.CloseHandle.argtypes = [wintypes.HANDLE]
    root = os.path.normcase(os.path.abspath(folder)) + os.sep
    snap = k.CreateToolhelp32Snapshot(2, 0)
    if not snap or snap == wintypes.HANDLE(-1).value:
        return []
    pids = []
    try:
        e = PE()
        e.dwSize = ctypes.sizeof(PE)
        ok = k.Process32FirstW(snap, ctypes.byref(e))
        while ok:
            if e.szExeFile.lower() in OUR_EXES and e.th32ProcessID != os.getpid():
                pids.append((e.th32ProcessID, e.szExeFile.lower()))
            ok = k.Process32NextW(snap, ctypes.byref(e))
    finally:
        k.CloseHandle(snap)
    out = []
    for pid, name in pids:
        h = k.OpenProcess(0x1000 | (0x0001 | 0x00100000 if act else 0), False, pid)   # QUERY_LIMITED | TERMINATE | SYNCHRONIZE
        if not h:
            continue
        try:
            buf = ctypes.create_unicode_buffer(1024)
            size = wintypes.DWORD(1024)
            if not k.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
                continue
            if not os.path.normcase(os.path.abspath(buf.value)).startswith(root):
                continue
            if act is None or act(k, h):
                out.append(name)
        finally:
            k.CloseHandle(h)
    return out


def kill_programs_under(folder, wait_ms=5000):
    """terminate our own programs that still run from folder (a caption test, an overlay started by hand). -> number"""
    def end(k, h):
        if not k.TerminateProcess(h, 1):
            return False
        k.WaitForSingleObject(h, wait_ms)
        return True
    return len(our_programs(folder, end))


def helper_running():
    try:
        return 'maddenkr_helper.exe' in our_programs(prog_root())
    except OSError:
        return False


def start_helper(wait_s=10.0):
    """start the installed waiting program with normal user rights. -> True when it is seen running"""
    import time
    exe = os.path.join(prog_root(), 'helper', 'MaddenKR_Helper.exe')
    if not os.path.isfile(exe):
        return False
    if helper_running():
        return True
    launch_unelevated(exe, ['--background'])
    t = time.monotonic() + wait_s
    while time.monotonic() < t:
        if helper_running():
            return True
        time.sleep(0.3)
    return False


def run_quiet(cmd, timeout=60):
    import subprocess
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=timeout, creationflags=CREATE_NO_WINDOW, env=clean_env())
        return r.returncode
    except (OSError, subprocess.TimeoutExpired):
        return None


# ---------------------------------------------------------------------- start-up registration (W4 helper\startup.py)
def _startup_module():
    try:
        import startup            # captions\helper\startup.py (W4, 표준 라이브러리만)
        return startup
    except ImportError:
        return None


RUN_KEY = r'Software\Microsoft\Windows\CurrentVersion\Run'
RUN_VALUE = 'MaddenKR_Helper'


def register_startup(exe):
    m = _startup_module()
    if m:
        return m.register_startup(exe)
    import winreg
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
        winreg.SetValueEx(k, RUN_VALUE, 0, winreg.REG_SZ, '"%s" --background' % exe)
    return True


def unregister_startup():
    m = _startup_module()
    if m:
        return m.unregister_startup()
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
            winreg.DeleteValue(k, RUN_VALUE)
        return True
    except FileNotFoundError:
        return False


def startup_registered():
    m = _startup_module()
    if m:
        return m.is_registered()
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_QUERY_VALUE) as k:
            return winreg.QueryValueEx(k, RUN_VALUE)[0]
    except FileNotFoundError:
        return None


# ---------------------------------------------------------------------- file helpers
def _rmtree(path):
    import shutil
    import stat

    def onerr(func, p, exc):
        try:
            os.chmod(p, stat.S_IWRITE)
            func(p)
        except OSError:
            pass
    if os.path.isdir(path):
        shutil.rmtree(path, onexc=onerr)
    return not os.path.exists(path)


def _rename(a, b, tries=6):
    """os.rename; a virus scanner may hold a fresh file for a moment"""
    import time
    for i in range(tries):
        try:
            return os.rename(a, b)
        except PermissionError:
            if i == tries - 1:
                raise
            time.sleep(0.4)


def _swap_in(new_dir, dest):
    """new_dir (complete) -> dest, replacing the old one. Raises OSError (e.g. a program in it is still running); then the
    old folder is still in place."""
    old = dest + '.old'
    if os.path.exists(old):
        if os.path.exists(dest):
            _rmtree(old)
        else:                                    # stopped between the two renames last time
            _rename(old, dest)
    if os.path.exists(dest):
        _rename(dest, old)
    try:
        _rename(new_dir, dest)
    except OSError:
        if os.path.exists(old) and not os.path.exists(dest):
            _rename(old, dest)
        raise
    if os.path.exists(old):
        _rmtree(old)


def fail_text(ex):
    """what to tell the user about a failed program step"""
    import errno
    import zipfile
    import zlib
    if isinstance(ex, (zipfile.BadZipFile, zlib.error, EOFError)):
        return '받은 압축 파일이 손상됐습니다(%s). zip을 다시 받아 모두 푼 뒤 다시 설치하세요.' % ex
    if isinstance(ex, OSError) and (ex.errno == errno.ENOSPC or getattr(ex, 'winerror', None) in (39, 112)):
        return '디스크 공간이 부족합니다. 공간을 비우고 다시 설치하세요.'
    return '%s\n실행 중인 자막 프로그램·오버레이·설치기 창을 닫고 다시 설치하세요.' % ex


def zip_prefix(names, marker):
    """the folder prefix in a zip whose <prefix><marker> exists ('' allowed)."""
    for n in names:
        if n.replace('\\', '/').endswith(marker):
            return n[:len(n) - len(marker)]
    return None


def zip_members(zip_path, prefix):
    import zipfile
    with zipfile.ZipFile(zip_path) as z:
        return [i for i in z.infolist() if i.filename.startswith(prefix) and not i.is_dir()]


def extract_folder(zip_path, prefix, dest, progress=None, done0=0, total=0, cancel=None):
    """extract every member under prefix into dest (via dest.new + swap). -> bytes written. On any failure dest is as it
    was and dest.new is removed."""
    import shutil
    import zipfile
    new = dest + '.new'
    if os.path.exists(new):
        _rmtree(new)
    try:
        os.makedirs(new)
        root = os.path.abspath(new)
        done = done0
        with zipfile.ZipFile(zip_path) as z:
            for info in z.infolist():
                if not info.filename.startswith(prefix) or info.is_dir():
                    continue
                rel = info.filename[len(prefix):]
                out = os.path.abspath(os.path.join(new, *rel.split('/')))
                if not out.startswith(root + os.sep):
                    raise OSError('압축 파일 안 경로가 올바르지 않습니다: %s' % info.filename)
                os.makedirs(os.path.dirname(out), exist_ok=True)
                with z.open(info) as src, open(out, 'wb') as dst:
                    shutil.copyfileobj(src, dst, 1 << 20)
                done += info.file_size
                if progress:
                    progress('programs', done, total)
                if cancel is not None and cancel.is_set():
                    raise InterruptedError
        _swap_in(new, dest)
    except BaseException:
        _rmtree(new)
        raise
    return done - done0


def copy_big(src, dst, progress=None, stage='copy', done0=0, total=0, cancel=None):
    """copy one big file with progress; skipped when dst has the same size and mtime (copy keeps mtime)."""
    import shutil
    st = os.stat(src)
    try:
        dt = os.stat(dst)
        if dt.st_size == st.st_size and int(dt.st_mtime) == int(st.st_mtime):
            if progress:
                progress(stage, done0 + st.st_size, total)
            return 0
    except FileNotFoundError:
        pass
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    tmp = dst + '.part'
    done = done0
    with open(src, 'rb') as f, open(tmp, 'wb') as g:
        while True:
            b = f.read(8 << 20)
            if not b:
                break
            g.write(b)
            done += len(b)
            if progress:
                progress(stage, done, total)
            if cancel is not None and cancel.is_set():
                g.close()
                raise InterruptedError
    shutil.copystat(src, tmp)
    os.replace(tmp, dst)
    return st.st_size


def clean_work(paths):
    """delete the core's temporary build folder, only while no other installer holds the state lock."""
    if not os.path.isdir(paths.work):
        return False
    try:
        import msvcrt
        f = open(paths.lock, 'a+')
    except OSError:
        return False
    try:
        f.seek(0)
        msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError:
        f.close()
        return False
    try:
        return _rmtree(paths.work)
    finally:
        try:
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
        except OSError:
            pass
        f.close()


def schedule_delete(path):
    """delete a folder after this process exits (the installed copy cannot delete its own folder while running)."""
    import subprocess
    windir = os.environ.get('WINDIR', r'C:\Windows')
    cmd = '"%s" /c ping 127.0.0.1 -n 4 >nul & rmdir /s /q "%s"' % (os.path.join(windir, 'System32', 'cmd.exe'), path)
    subprocess.Popen(cmd, creationflags=CREATE_NO_WINDOW | DETACHED_PROCESS, close_fds=True, cwd=windir)


def mask_user(text):
    """no Windows account name in a log that may be shared (same rules as the record file)"""
    from krpatch.report import mask_text
    return mask_text(text)


# ---------------------------------------------------------------------- window snapshot (test option --shots)
def snap_window(hwnd, path):
    """PrintWindow -> PNG (no Pillow)."""
    import ctypes
    import struct
    import zlib
    from ctypes import wintypes
    u, g = ctypes.windll.user32, ctypes.windll.gdi32
    H = ctypes.c_void_p
    u.GetWindowRect.argtypes = [H, ctypes.POINTER(wintypes.RECT)]
    u.GetWindowDC.argtypes = [H]
    u.GetWindowDC.restype = H
    u.ReleaseDC.argtypes = [H, H]
    u.PrintWindow.argtypes = [H, H, wintypes.UINT]
    g.CreateCompatibleDC.argtypes = [H]
    g.CreateCompatibleDC.restype = H
    g.CreateCompatibleBitmap.argtypes = [H, ctypes.c_int, ctypes.c_int]
    g.CreateCompatibleBitmap.restype = H
    g.SelectObject.argtypes = [H, H]
    g.SelectObject.restype = H
    g.DeleteObject.argtypes = [H]
    g.DeleteDC.argtypes = [H]
    g.GetDIBits.argtypes = [H, H, wintypes.UINT, wintypes.UINT, ctypes.c_void_p, ctypes.c_void_p, wintypes.UINT]
    r = wintypes.RECT()
    u.GetWindowRect(hwnd, ctypes.byref(r))
    w, h = r.right - r.left, r.bottom - r.top
    hdc = u.GetWindowDC(hwnd)
    mdc = g.CreateCompatibleDC(hdc)
    bmp = g.CreateCompatibleBitmap(hdc, w, h)
    old = g.SelectObject(mdc, bmp)
    u.PrintWindow(hwnd, mdc, 2)                      # PW_RENDERFULLCONTENT

    class BIH(ctypes.Structure):
        _fields_ = [('biSize', wintypes.DWORD), ('biWidth', ctypes.c_long), ('biHeight', ctypes.c_long),
                    ('biPlanes', wintypes.WORD), ('biBitCount', wintypes.WORD), ('biCompression', wintypes.DWORD),
                    ('biSizeImage', wintypes.DWORD), ('biXPelsPerMeter', ctypes.c_long),
                    ('biYPelsPerMeter', ctypes.c_long), ('biClrUsed', wintypes.DWORD),
                    ('biClrImportant', wintypes.DWORD)]
    bi = BIH(ctypes.sizeof(BIH), w, -h, 1, 32, 0, 0, 0, 0, 0, 0)
    buf = ctypes.create_string_buffer(w * h * 4)
    g.GetDIBits(mdc, bmp, 0, h, buf, ctypes.byref(bi), 0)
    g.SelectObject(mdc, old)
    g.DeleteObject(bmp)
    g.DeleteDC(mdc)
    u.ReleaseDC(hwnd, hdc)
    raw = buf.raw
    rgb = bytearray(w * h * 3)
    rgb[0::3], rgb[1::3], rgb[2::3] = raw[2::4], raw[1::4], raw[0::4]
    stride = w * 3
    data = b''.join(b'\x00' + bytes(rgb[y * stride:(y + 1) * stride]) for y in range(h))

    def chunk(t, d):
        return struct.pack('>I', len(d)) + t + d + struct.pack('>I', zlib.crc32(t + d) & 0xffffffff)
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, 'wb') as f:
        f.write(b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', w, h, 8, 2, 0, 0, 0))
                + chunk(b'IDAT', zlib.compress(data, 6)) + chunk(b'IEND', b''))
    return path


# ====================================================================== data sources
class Sources:
    """what this installer can install: data files next to the exe (or the installed copy's data)."""
    def __init__(self, data_dir=None):
        self.data_dir = os.path.abspath(data_dir or os.path.join(app_dir(), 'data'))
        self.from_install = running_from_install()
        d = self.data_dir
        self.krp = self._f(os.path.join(d, 'text.krp'))
        self.wmx = self._f(os.path.join(d, 'captions.wmx'))
        self.captions_zip = self._f(os.path.join(d, CAPTIONS_ZIP))
        self.overlay_zip = self._f(os.path.join(d, OVERLAY_ZIP))
        pr = prog_root()
        self.inst_captions = os.path.isfile(os.path.join(pr, 'captions', 'MaddenKR_Captions.exe'))
        self.inst_helper = os.path.isfile(os.path.join(pr, 'helper', 'MaddenKR_Helper.exe'))
        self.inst_overlay = os.path.isfile(os.path.join(pr, 'overlay', 'MaddenKR_Overlay.exe'))
        self.inst_wmx = self._f(os.path.join(pr, 'setup', 'data', 'captions.wmx'))
        self.inst_krp = self._f(os.path.join(pr, 'setup', 'data', 'text.krp'))      # the version that is installed now

    @staticmethod
    def _f(p):
        return p if os.path.isfile(p) else None

    def can_captions_app(self):
        return bool(self.captions_zip) or self.inst_captions

    def can_overlay(self):
        return bool(self.overlay_zip) or self.inst_overlay

    def wmx_for_uninstall(self):
        return self.wmx or self.inst_wmx


def load_engine():
    """W2 wmxengine as a top-level module (frozen exe: bundled; dev: installer\\wmx on sys.path)."""
    try:
        import wmxengine
        return wmxengine
    except Exception:
        return None


# ====================================================================== finishing / removal of programs
class Finisher:
    """design 4-4 step 7 (after the game files): programs, start-up, shortcuts, state. Each step records
    (name, 'ok'|'fail'|'skip', text); a failure does not stop the next steps."""
    def __init__(self, src, opts, game, log, progress, cancel):
        self.src, self.opts, self.game = src, opts, game
        self.log, self.progress, self.cancel = log, progress, cancel
        self.steps = []
        self.pr = prog_root()
        self.ocr = None
        self.was_running = False
        self.cancelled = False

    def step(self, name, status, text):
        self.steps.append(dict(name=name, status=status, text=text))
        self.log(('  ✓ ' if status == 'ok' else '  ✗ ' if status == 'fail' else '  - ') + '%s: %s' % (name, text))

    def stop_helper(self):
        self.was_running = helper_running()
        exe = os.path.join(self.pr, 'helper', 'MaddenKR_Helper.exe')
        if os.path.isfile(exe) and self.was_running:
            self.progress('stop', 0, 1)
            run_quiet([exe, '--stop'], timeout=30)
        if os.path.isdir(self.pr) and not self.src.from_install:
            try:
                kill_programs_under(self.pr)
                left = our_programs(self.pr)
            except OSError:
                left = []
            if left:
                self.step('대기 프로그램 끄기', 'fail', '끄지 못한 프로그램이 있습니다: %s' % ', '.join(sorted(set(left))))
            elif self.was_running:
                self.step('대기 프로그램 끄기', 'ok', '설치된 대기 프로그램(과 자막·오버레이)을 껐습니다.')
        self.progress('stop', 1, 1)

    def restart_helper(self):
        """설치 전에 켜져 있었거나 자동 대기를 골랐으면 켜 둔다(취소·실패 때도)."""
        if not self.need_helper() or not (self.was_running or self.opts['startup']):
            return
        if not os.path.isfile(os.path.join(self.pr, 'helper', 'MaddenKR_Helper.exe')):
            return
        self.progress('helper', 0, 1)
        try:
            ok = start_helper()
        except OSError:
            ok = False
        self.step('대기 프로그램 켜기', 'ok' if ok else 'fail',
                  '켰습니다. 이제 게임을 켜면 자막·오버레이가 뜹니다.' if ok else
                  '켜지 못했습니다. 바탕화면 바로가기로 켜거나 Windows에 다시 로그인하세요.')
        self.progress('helper', 1, 1)

    def need_helper(self):
        return self.opts['captions'] or self.opts['overlay']

    def failed(self):
        """names of the steps that did not work (missing OCR is only advice)"""
        return [s['name'] for s in self.steps if s['status'] == 'fail' and s['name'] != '영어 문자 인식(OCR)']

    def run(self, res):
        """never raises: the game files are already done, so a problem here is a failed step, not a failed install"""
        try:
            self.stop_helper()
            self._run(res)
        except Exception as ex:          # noqa: BLE001
            self.step('마무리', 'fail', '%s: %s' % (type(ex).__name__, ex))
        self.save_state(res)
        self.restart_helper()

    def _run(self, res):
        o = self.opts
        # ---- programs (captions + helper, overlay)
        if self.src.from_install:
            self.step('프로그램 파일', 'skip', '설치된 사본에서 실행 중이라 프로그램 파일은 그대로 둡니다.')
        else:
            jobs = []
            if self.need_helper() and self.src.captions_zip:
                names = [i.filename for i in __import__('zipfile').ZipFile(self.src.captions_zip).infolist()]
                base = zip_prefix(names, 'captions/MaddenKR_Captions.exe')
                if base is None:
                    self.step('자막 프로그램', 'fail', '%s 안에 자막 프로그램이 없습니다.' % CAPTIONS_ZIP)
                else:
                    jobs.append(('자막 프로그램', self.src.captions_zip, base + 'captions/', os.path.join(self.pr, 'captions')))
                    jobs.append(('대기 프로그램', self.src.captions_zip, base + 'helper/', os.path.join(self.pr, 'helper')))
            elif self.need_helper():
                self.step('자막 프로그램', 'fail', 'data 폴더에 %s가 없습니다.' % CAPTIONS_ZIP)
            if o['overlay'] and self.src.overlay_zip:
                names = [i.filename for i in __import__('zipfile').ZipFile(self.src.overlay_zip).infolist()]
                base = zip_prefix(names, 'MaddenKR_Overlay.exe')
                if base is None:
                    self.step('화면 번역 오버레이', 'fail', '%s 안에 오버레이가 없습니다.' % OVERLAY_ZIP)
                else:
                    jobs.append(('화면 번역 오버레이', self.src.overlay_zip, base, os.path.join(self.pr, 'overlay')))
            total = sum(sum(i.file_size for i in zip_members(z, p)) for _, z, p, _ in jobs)
            done = 0
            for name, z, p, dest in jobs:
                try:
                    n = extract_folder(z, p, dest, self.progress, done, total, self.cancel)
                    done += n
                    self.step(name, 'ok', '%s (%s)' % (dest, mb(n)))
                except InterruptedError:
                    self.cancelled = True
                    self.step(name, 'fail', '취소해서 바꾸지 않았습니다(예전 것이 있으면 그대로 있습니다).')
                    break
                except Exception as ex:      # noqa: BLE001 - OSError, damaged zip ...
                    self.step(name, 'fail', '설치하지 못했습니다(예전 것이 있으면 그대로 있습니다): %s' % fail_text(ex))
            if not o['overlay'] and os.path.isdir(os.path.join(self.pr, 'overlay')):
                ok = _rmtree(os.path.join(self.pr, 'overlay'))
                self.step('화면 번역 오버레이', 'ok' if ok else 'fail',
                          '선택하지 않아 예전에 설치된 오버레이를 지웠습니다.' if ok else '예전 오버레이 폴더를 지우지 못했습니다.')
            if not self.need_helper():
                for sub in ('captions', 'helper'):
                    if os.path.isdir(os.path.join(self.pr, sub)):
                        _rmtree(os.path.join(self.pr, sub))
            if self.cancelled:
                self.step('설치기 사본', 'fail', '취소해서 만들지 않았습니다.')
            else:
                self.copy_setup()
        # ---- helper settings (%LOCALAPPDATA%\MaddenKR\helper.json)
        if self.need_helper():
            self.write_helper_json()
        # ---- start-up registration
        helper = os.path.join(self.pr, 'helper', 'MaddenKR_Helper.exe')
        have_helper = os.path.isfile(helper)
        if o['startup'] and have_helper and self.need_helper():
            try:
                register_startup(helper)
                self.step('Windows 시작 시 자동 대기', 'ok', '등록했습니다(다음 로그인부터 자동으로 대기).')
            except OSError as ex:
                self.step('Windows 시작 시 자동 대기', 'fail', '등록하지 못했습니다: %s' % ex)
        else:
            had = startup_registered()
            try:
                unregister_startup()
            except OSError:
                pass
            if had:
                self.step('Windows 시작 시 자동 대기', 'ok', '선택하지 않아 예전 등록을 지웠습니다.')
        # ---- shortcuts
        steam = self.is_steam()
        desk = desktop_dir()
        lnk = os.path.join(desk, SHORTCUT_NAME + '.lnk') if desk else None
        if o['shortcut'] and have_helper and self.need_helper() and lnk:
            try:
                make_shortcut(lnk, helper, '--launch-steam' if steam else '--hint', os.path.dirname(helper),
                              '매든 NFL 27 한글 자막·오버레이 대기' + (' + 스팀으로 게임 실행' if steam else ''),
                              helper)                     # IconLocation = 도우미 exe(새 아이콘이 들어 있음)
                self.step('바탕화면 바로가기', 'ok', '"%s" (%s)' % (SHORTCUT_NAME, '스팀으로 게임도 켬' if steam else
                                                             '대기 프로그램만 켬, 게임은 직접 실행'))
            except OSError as ex:
                self.step('바탕화면 바로가기', 'fail', '만들지 못했습니다: %s' % ex)
        elif lnk and os.path.exists(lnk):
            try:
                os.remove(lnk)
                self.step('바탕화면 바로가기', 'ok', '선택하지 않아 예전 바로가기를 지웠습니다.')
            except OSError:
                pass
        self.remove_legacy_startmenu()
        self.res_shortcut = lnk if (lnk and os.path.exists(lnk)) else None
        # ---- overlay OCR check
        if o['overlay']:
            self.check_ocr()

    def is_steam(self):
        g = self.game
        if g is None:
            return False
        return g.source == 'steam' or bool(g.acf) or (g.store or '').strip().lower() == 'steam'

    def copy_setup(self):
        """installer copy (exe + _internal) + data\\text.krp, captions.wmx for repair / uninstall."""
        dest = os.path.join(self.pr, 'setup')
        if not getattr(sys, 'frozen', False):
            self.step('설치기 사본', 'skip', '개발 실행이라 설치기 사본은 만들지 않습니다.')
            return
        # everything goes into setup.new first: the old copy (needed for an uninstall) stays until the new one is complete
        import shutil
        new = dest + '.new'
        try:
            _rmtree(new)
            src = app_dir()
            shutil.copytree(src, new, ignore=lambda d, names: [n for n in names if same_path(d, src) and n == 'data'])
            files = [f for f in (self.src.krp, self.src.wmx) if f]
            total = sum(os.path.getsize(f) for f in files)
            done = 0
            for f in files:
                out = os.path.join(new, 'data', os.path.basename(f))
                self.reuse(f, os.path.join(dest, 'data', os.path.basename(f)), out)
                copy_big(f, out, self.progress, 'copy', done, total, self.cancel)
                done += os.path.getsize(f)
            _swap_in(new, dest)
            self.step('설치기 사본', 'ok', '%s (제거·수리용, 자막 제거용 데이터 %s 포함)' % (dest, mb(total)))
        except InterruptedError:
            self.cancelled = True
            self.step('설치기 사본', 'fail', '취소했습니다(예전 사본은 그대로).')
        except Exception as ex:      # noqa: BLE001
            self.step('설치기 사본', 'fail', '만들지 못했습니다(예전 사본은 그대로, 받은 압축 파일의 설치기로도 제거할 수 있습니다): %s' % fail_text(ex))
        finally:
            _rmtree(new)

    @staticmethod
    def reuse(src, have, out):
        """the big caption data is usually unchanged: link the present copy instead of writing 570 MB again (copy_big then
        sees the same size and time and skips it)"""
        try:
            a, b = os.stat(src), os.stat(have)
            if a.st_size == b.st_size and int(a.st_mtime) == int(b.st_mtime):
                os.makedirs(os.path.dirname(out), exist_ok=True)
                os.link(have, out)
        except OSError:
            pass

    def remove_legacy_startmenu(self):
        """시작 메뉴 바로가기는 만들지 않는다. 예전 시험판이 만든 것이 있으면 지우기만 한다."""
        remove_legacy_startmenu()

    def write_helper_json(self):
        import json
        p = os.path.join(user_root(), 'helper.json')
        try:
            d = {}
            try:
                with open(p, encoding='utf-8-sig') as f:
                    d = json.load(f) or {}
            except (OSError, ValueError):
                d = {}
            d['captions_enabled'] = bool(self.opts['captions'])
            d['overlay_enabled'] = bool(self.opts['overlay'])
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p + '.tmp', 'w', encoding='utf-8') as f:
                json.dump(d, f, ensure_ascii=False, indent=1)
            os.replace(p + '.tmp', p)
        except OSError as ex:
            self.step('대기 프로그램 설정', 'fail', '저장하지 못했습니다: %s' % ex)

    def check_ocr(self):
        import json
        import tempfile
        exe = os.path.join(self.pr, 'overlay', 'MaddenKR_Overlay.exe')
        if not os.path.isfile(exe):
            return
        out = os.path.join(tempfile.gettempdir(), 'MaddenKR_ocr_%d.json' % os.getpid())
        rc = run_quiet([exe, '--check-ocr', '--check-out', out], timeout=60)
        howto = None
        try:
            with open(out, encoding='utf-8-sig') as f:
                howto = (json.load(f) or {}).get('howto')
            os.remove(out)
        except (OSError, ValueError):
            pass
        self.ocr = dict(code=rc, text=OCR_TEXT.get(rc, OCR_TEXT[12]), howto=howto or OCR_HOWTO)
        if rc == 0:
            self.step('영어 문자 인식(OCR)', 'ok', OCR_TEXT[0])
        else:
            self.step('영어 문자 인식(OCR)', 'fail', '%s (코드 %s) 결과 화면의 안내를 보세요.' % (self.ocr['text'], rc))

    def save_state(self, res):
        try:
            from krpatch import statefile, Paths
            paths = Paths()
            d = statefile.load_installed(paths) or {}
            if self.game is not None and self.game.game_version:
                d['game_version'] = self.game.game_version      # W4 도우미가 게임 업데이트를 알아보는 기준
            comps = d.setdefault('components', {})
            pr = self.pr
            comps['programs'] = dict(dir=pr, captions=os.path.isfile(os.path.join(pr, 'captions', 'MaddenKR_Captions.exe')),
                                     helper=os.path.isfile(os.path.join(pr, 'helper', 'MaddenKR_Helper.exe')),
                                     setup_copy=os.path.isfile(os.path.join(pr, 'setup', 'MaddenKR_Setup.exe')),
                                     startup=bool(startup_registered()), shortcut=getattr(self, 'res_shortcut', None),
                                     font=res.get('caption_font_path') if res.get('caption_font') else None,
                                     version=APP_VERSION)
            if self.opts['overlay'] and os.path.isfile(os.path.join(pr, 'overlay', 'MaddenKR_Overlay.exe')):
                comps['overlay'] = dict(installed=True, dir=os.path.join(pr, 'overlay'),
                                        ocr=(self.ocr or {}).get('code'))
            else:
                comps.pop('overlay', None)
            statefile.save_installed(paths, d)
        except Exception as ex:          # noqa: BLE001
            self.step('설치 상태 저장', 'fail', '%s: %s' % (type(ex).__name__, ex))


def remove_programs(log, keep_setup=False):
    """uninstall side of the programs: stop, start-up, shortcuts, folders. -> (steps, pending_delete or None)"""
    steps = []

    def st(name, status, text):
        steps.append(dict(name=name, status=status, text=text))
        log(('  ✓ ' if status == 'ok' else '  ✗ ' if status == 'fail' else '  - ') + '%s: %s' % (name, text))
    pr = prog_root()
    exe = os.path.join(pr, 'helper', 'MaddenKR_Helper.exe')
    if os.path.isfile(exe):
        run_quiet([exe, '--stop'], timeout=30)
    if os.path.isdir(pr):
        try:
            n = kill_programs_under(pr)
            left = our_programs(pr)
            if left:
                st('프로그램 끄기', 'fail', '끄지 못했습니다: %s' % ', '.join(sorted(set(left))))
            elif n:
                st('프로그램 끄기', 'ok', '대기 프로그램·자막·오버레이를 껐습니다.')
        except OSError:
            pass
    try:
        had = startup_registered()
        unregister_startup()
        if had:
            st('Windows 시작 시 자동 대기', 'ok', '등록을 지웠습니다.')
    except OSError as ex:
        st('Windows 시작 시 자동 대기', 'fail', '등록을 지우지 못했습니다: %s' % ex)
    desk = desktop_dir()
    lnks = [os.path.join(desk, SHORTCUT_NAME + '.lnk')] if desk else []
    legacy = remove_legacy_startmenu()             # 시작 메뉴 바로가기: 만들지 않음, 예전 것이 있으면 지움
    if legacy:
        st('바로가기', 'ok', '지웠습니다: %s' % os.path.basename(legacy))
    for lnk in lnks:
        if os.path.exists(lnk):
            try:
                os.remove(lnk)
                st('바로가기', 'ok', '지웠습니다: %s' % os.path.basename(lnk))
            except OSError as ex:
                st('바로가기', 'fail', '지우지 못했습니다: %s' % ex)
    pending = None
    for sub in ('captions', 'helper', 'overlay'):
        d = os.path.join(pr, sub)
        if os.path.isdir(d):
            ok = _rmtree(d)
            st('프로그램 폴더', 'ok' if ok else 'fail', ('지웠습니다: ' if ok else '지우지 못했습니다(실행 중?): ') + sub)
    for sub in ('captions', 'helper', 'overlay', 'setup'):          # leftovers of an interrupted installation
        for ext in ('.new', '.old'):
            _rmtree(os.path.join(pr, sub + ext))
    for p in (os.path.join(user_root(), 'helper.json'), os.path.join(user_root(), 'fonts')):
        if os.path.isdir(p):
            _rmtree(p)
        elif os.path.isfile(p):
            try:
                os.remove(p)
            except OSError:
                pass
    setup = os.path.join(pr, 'setup')
    if os.path.isdir(setup):
        if keep_setup:
            st('설치기 사본', 'skip', '확인이 더 필요한 곳이 있어 남겨 둡니다(다시 제거할 때 사용): %s' % setup)
        elif running_from_install():
            pending = pr
            st('설치기 사본', 'ok', '이 창을 닫으면 지웁니다: %s' % setup)
        else:
            ok = _rmtree(setup)
            st('설치기 사본', 'ok' if ok else 'fail', ('지웠습니다: ' if ok else '지우지 못했습니다: ') + setup)
    if pending is None and not keep_setup and os.path.isdir(pr):
        try:
            if not os.listdir(pr):
                os.rmdir(pr)
        except OSError:
            pass
    return steps, pending


def purge_user_data(log):
    """설정·기록 삭제(사용자가 고른 경우만): W1 purge(state, backup, work, logs) + captions\\, overlay\\ 설정·기록."""
    from krpatch import Paths, purge
    paths = Paths()
    for sub in ('captions', 'overlay', 'fonts'):
        _rmtree(os.path.join(paths.root, sub))
    for f in ('helper.json',):
        try:
            os.remove(os.path.join(paths.root, f))
        except OSError:
            pass
    purge(paths, logs=True)
    left = os.path.isdir(paths.root) and any(n not in ('state',) for n in os.listdir(paths.root))
    log('  ✓ 설정·기록: %s' % ('지웠습니다.' if not left else '일부 남았습니다: %s' % paths.root))
    return not left


# ====================================================================== UI
def parse_args(argv):
    import argparse
    ap = argparse.ArgumentParser(add_help=False)
    ap.add_argument('--data')
    ap.add_argument('--game-dir')
    ap.add_argument('--no-autodetect', action='store_true')
    ap.add_argument('-j', '--jobs', type=int)
    ap.add_argument('--allow-running', action='store_true')
    ap.add_argument('--auto', default='')
    ap.add_argument('--auto-components', default='text,captions')
    ap.add_argument('--auto-no-startup', action='store_true')
    ap.add_argument('--auto-no-shortcut', action='store_true')
    ap.add_argument('--auto-purge', action='store_true')
    ap.add_argument('--auto-test-caption', action='store_true')
    ap.add_argument('--auto-cancel-stage')          # press [취소] when this stage reaches 10% (test)
    ap.add_argument('--shots')
    ap.add_argument('--result-json')
    ap.add_argument('--exit-when-done', action='store_true')
    a, _ = ap.parse_known_args(argv)
    return a


class App:
    def __init__(self, root, args):
        import queue
        import threading
        import time
        import tkinter as tk
        from tkinter import ttk, scrolledtext
        self.tk, self.ttk = tk, ttk
        self.root = root
        self.args = args
        self.q = queue.Queue()
        self.cancel = threading.Event()
        self.busy = None
        self.stage = None
        self.lines = []
        self.game_dir = args.game_dir
        self.autodetect = not args.no_autodetect and not args.game_dir
        self.src = Sources(args.data)
        self.engine = load_engine()
        self.status = None              # start-page status dict
        self.scan_res = None
        self.result = None              # last install/uninstall result
        self.result_op = None
        self.finish_steps = []
        self.ocr = None
        self.patcher = None             # Patcher of the last install/uninstall (record file)
        self.pending_delete = None
        self.auto = [x.strip() for x in (args.auto or '').split(',') if x.strip()]
        self.auto_mode = bool(self.auto)
        self.auto_results = dict(steps=[], shots=[])
        self.shot_n = 0
        self.started = time.strftime('%Y-%m-%d %H:%M:%S')

        root.title('%s %s 설치' % (APP_TITLE, APP_VERSION))
        try:                                  # window / taskbar icon (bundled next to the modules in the exe)
            ico = os.path.join(getattr(sys, '_MEIPASS', None) or os.path.join(app_dir(), '..', 'assets'), 'MaddenKR.ico')
            if os.path.isfile(ico):
                root.iconbitmap(default=ico)
        except tk.TclError:
            pass
        try:
            k = max(1.0, root.winfo_fpixels('1i') / 96.0)
        except tk.TclError:
            k = 1.0
        self.px = lambda n: int(round(n * k))
        px = self.px
        root.geometry('%dx%d' % (px(820), px(660)))
        root.minsize(px(720), px(600))
        try:
            ttk.Style().theme_use('vista')
        except tk.TclError:
            pass
        st = ttk.Style()
        st.configure('.', font=('Malgun Gothic', 10))
        root.option_add('*Dialog.msg.font', ('Malgun Gothic', 10))
        st.configure('H.TLabel', font=('Malgun Gothic', 15, 'bold'))
        st.configure('S.TLabel', font=('Malgun Gothic', 11, 'bold'))
        st.configure('Small.TLabel', font=('Malgun Gothic', 9), foreground='#444444')
        st.configure('Warn.TLabel', foreground='#8a4b00')
        st.configure('Err.TLabel', foreground='#b00020')
        st.configure('Ok.TLabel', foreground='#1b6e20')
        st.configure('Big.TButton', font=('Malgun Gothic', 10, 'bold'))

        head = ttk.Frame(root)
        head.pack(fill='x', padx=14, pady=(10, 2))
        self.head_lbl = ttk.Label(head, text='%s %s' % (APP_TITLE, APP_VERSION), style='H.TLabel')
        self.head_lbl.pack(side='left')
        self.head_sub = ttk.Label(head, text='', style='Small.TLabel')
        self.head_sub.pack(side='right')
        ttk.Separator(root).pack(fill='x', padx=10)

        self.body = ttk.Frame(root)
        self.body.pack(fill='both', expand=True, padx=14, pady=6)
        # log area (progress / result pages)
        self.logf = ttk.LabelFrame(root, text='진행 기록')
        self.logbox = scrolledtext.ScrolledText(self.logf, height=7, wrap='word', state='disabled',
                                                font=('Malgun Gothic', 9))
        self.logbox.pack(fill='both', expand=True, padx=4, pady=4)
        self.pages = {}
        self.page = None
        for name in ('start', 'components', 'scan', 'progress', 'result', 'uninstall'):
            f = ttk.Frame(self.body)
            self.pages[name] = f
            getattr(self, 'build_' + name)(f)
        root.protocol('WM_DELETE_WINDOW', self.on_close)
        self.log('설치 프로그램 %s 시작 (%s)%s' % (APP_VERSION, self.started, ' · 관리자 권한' if is_admin() else ''))
        self.other_user = other_user()
        if self.other_user:
            self.log('주의: 로그인한 계정과 다른 관리자 계정으로 실행됐습니다.')
        self.show('start')
        root.after(80, self.pump)
        root.after(150, self.refresh)

    # ------------------------------------------------------------------ generic helpers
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

    def show(self, name):
        if self.page:
            self.pages[self.page].pack_forget()
        self.page = name
        self.pages[name].pack(fill='both', expand=True)
        if name in ('progress', 'result'):
            self.logf.pack(fill='both', expand=(name == 'progress'), padx=14, pady=(0, 10))
        else:
            self.logf.pack_forget()

    def snap(self, label):
        if not self.args.shots:
            return
        self.root.update_idletasks()
        self.root.update()
        try:
            import ctypes
            hwnd = ctypes.windll.user32.GetAncestor(self.root.winfo_id(), 2)
            self.shot_n += 1
            p = os.path.join(self.args.shots, '%02d_%s.png' % (self.shot_n, label))
            snap_window(hwnd, p)
            self.auto_results['shots'].append(p)
        except Exception as ex:      # noqa: BLE001
            self.log('스크린샷 실패: %s' % ex)

    def wrap(self, parent, text, style=None, width=760, **kw):
        lbl = self.ttk.Label(parent, text=text, wraplength=self.px(width), justify='left', **({'style': style} if style else {}))
        lbl.pack(anchor='w', **kw)
        return lbl

    def make_patcher(self, game_dir=None, wmx_path=None, krp=True):
        from krpatch import Patcher
        put = self.q.put
        kw = dict(game_dir=game_dir if game_dir is not None else self.game_dir,
                  jobs=self.args.jobs, on_progress=lambda s, d, t: put(('progress', s, d, t)),
                  on_log=lambda text: put(('log', text)), cancel=self.cancel, allow_running=self.args.allow_running,
                  wmx_engine=self.engine, old_krps=[self.src.inst_krp] if self.src.inst_krp else [])
        return Patcher(krp_path=self.src.krp if krp else None, wmx_path=wmx_path if wmx_path is not None else self.src.wmx,
                       **kw)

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
                from krpatch import PatchError, PatchCancelled
                if isinstance(ex, PatchCancelled):
                    self.q.put(('cancelled', op, str(ex), getattr(ex, 'result', None)))
                elif isinstance(ex, PatchError):
                    self.q.put(('error', op, str(ex), None))
                else:
                    self.q.put(('error', op, '예상하지 못한 오류가 났습니다: %s: %s' % (type(ex).__name__, ex),
                                traceback.format_exc()))
        threading.Thread(target=run, name='maddenkr-' + op, daemon=True).start()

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
                    self.busy = None
                    getattr(self, 'done_' + msg[1])(msg[2])
                    self.set_buttons()
                elif kind == 'cancelled':
                    self.busy = None
                    self.on_cancelled(msg[1], msg[2], msg[3])
                    self.set_buttons()
                elif kind == 'error':
                    self.busy = None
                    if msg[3]:
                        self.lines.append(msg[3])
                    self.on_error(msg[1], msg[2])
                    self.set_buttons()
        except queue.Empty:
            pass
        self.root.after(80, self.pump)

    def on_progress(self, stage, done, total):
        from krpatch import STAGES
        self.stage = stage
        pct = (done * 100.0 / total) if total else 100.0
        name = STAGES.get(stage) or EXTRA_STAGES.get(stage, stage)
        if self.page == 'progress':
            self.pg_bar.configure(value=pct)
            if stage in ('programs', 'copy'):
                self.pg_stage.set('%s  %s / %s  (%d%%)' % (name, mb(done), mb(total), pct))
            else:
                self.pg_stage.set('%s  %s / %s  (%d%%)' % (name, fmt(done), fmt(total), pct))
            if self.auto_mode and stage == 'build' and not getattr(self, '_snapped_build', False) and pct > 20:
                self._snapped_build = True
                self.snap('progress_build')
            if (self.auto_mode and stage == self.args.auto_cancel_stage and pct >= 10
                    and not getattr(self, '_auto_cancelled', False)):
                self._auto_cancelled = True
                self.on_cancel()
                self.snap('progress_cancel')
        elif self.page == 'scan':
            self.sc_bar.configure(value=pct)
            self.sc_stage.set('%s  %d%%' % (name, pct))

    def set_buttons(self):
        idle = self.busy is None
        st = 'normal' if idle else 'disabled'
        for b in (self.b_auto, self.b_pick, self.b_next, self.b_uninst):
            b.configure(state=st)
        ok_game = bool(self.status and self.status.get('game') and self.status['game'].valid)
        if idle and not ok_game:
            self.b_next.configure(state='disabled')
            self.b_uninst.configure(state='disabled')
        if idle and not (self.src.krp or self.src.wmx):
            self.b_next.configure(state='disabled')
        self.b_scan_back.configure(state=st)
        scan_ok = bool(self.scan_res and not self.scan_res.get('errors'))
        self.b_install.configure(state='normal' if idle and scan_ok else 'disabled')
        self.b_un_go.configure(state=st)
        self.b_un_back.configure(state=st)
        self.b_cancel.configure(state='normal' if self.busy in ('install', 'uninstall') else 'disabled')

    # ================================================================== page: start
    def build_start(self, f):
        ttk = self.ttk
        self.wrap(f, RISK_TEXT, 'Warn.TLabel', pady=(0, 6))
        warn = self.tk.Frame(f, background='#fff4ce', highlightbackground='#e0b000', highlightthickness=1)
        warn.pack(fill='x', pady=(0, 8))
        self.tk.Label(warn, text='⚠ ' + WARN_01, background='#fff4ce', wraplength=self.px(740), justify='left',
                      font=('Malgun Gothic', 10, 'bold'), foreground='#5a3d00').pack(anchor='w', padx=8, pady=(6, 2))
        self.tk.Label(warn, text=INTEGRITY_HOWTO, background='#fff4ce', wraplength=self.px(740), justify='left',
                      font=('Malgun Gothic', 9), foreground='#5a3d00').pack(anchor='w', padx=8, pady=(0, 6))
        info = ttk.LabelFrame(f, text='게임')
        info.pack(fill='x')
        info.columnconfigure(1, weight=1)
        self.sv = {}
        rows = [('dir', '게임 폴더'), ('ver', '게임 버전'), ('state', '설치 상태'), ('data', '패치 데이터'), ('problems', '확인 사항')]
        for r, (k, label) in enumerate(rows):
            ttk.Label(info, text=label + ':').grid(row=r, column=0, sticky='nw', padx=(8, 6), pady=2)
            self.sv[k] = self.tk.StringVar(value='확인 중…' if k != 'problems' else '')
            lbl = ttk.Label(info, textvariable=self.sv[k], wraplength=self.px(500), justify='left')
            lbl.grid(row=r, column=1, sticky='w', pady=2)
            if k == 'problems':
                lbl.configure(style='Err.TLabel')
                self.lbl_problems = lbl
        bf = ttk.Frame(info)
        bf.grid(row=0, column=2, rowspan=2, sticky='ne', padx=8, pady=2)
        self.b_auto = ttk.Button(bf, text='자동 찾기', command=self.on_autodetect)
        self.b_auto.pack(fill='x')
        self.b_pick = ttk.Button(bf, text='폴더 직접 선택…', command=self.on_folder)
        self.b_pick.pack(fill='x', pady=(4, 0))
        bb = ttk.Frame(f)
        bb.pack(fill='x', side='bottom', pady=(8, 0))
        self.b_uninst = ttk.Button(bb, text='제거(원본으로 되돌리기)…', command=lambda: self.show_uninstall())
        self.b_uninst.pack(side='left')
        ttk.Button(bb, text='닫기', command=self.on_close, width=10).pack(side='right')
        self.b_next = ttk.Button(bb, text='다음 >', style='Big.TButton', command=self.show_components, width=12)
        self.b_next.pack(side='right', padx=6)
        self.wrap(f, '제보·새 버전 소식: %s' % REPO_URL, 'Small.TLabel', side='bottom', pady=(6, 0))

    def on_autodetect(self):
        self.game_dir = None
        self.autodetect = True
        self.log('게임 폴더 자동 찾기')
        self.refresh()

    def on_folder(self):
        from tkinter import filedialog
        g = (self.status or {}).get('game')
        d = filedialog.askdirectory(parent=self.root, title='Madden NFL 27 게임 폴더 선택 (Madden27.exe가 있는 폴더)',
                                    initialdir=self.game_dir or (g.game_dir if g else None) or 'C:\\')
        if not d:
            return
        self.set_game_dir(os.path.normpath(d))

    def set_game_dir(self, d):
        self.game_dir = d
        self.autodetect = False
        self.log('게임 폴더를 직접 지정했습니다: %s' % d)
        self.refresh()

    def refresh(self):
        if self.busy:
            return
        for k in ('dir', 'ver', 'state'):
            self.sv[k].set('확인 중…')
        self.sv['problems'].set('')
        game_dir, autodetect = self.game_dir, self.autodetect

        def work():
            out = dict(game=None)
            if not game_dir and not autodetect:
                out['not_found'] = '게임 폴더를 지정하지 않았습니다. [폴더 직접 선택…]을 누르세요.'
                return out
            p = self.make_patcher(game_dir=game_dir or None)
            out['info'] = p.info()
            try:
                out['game'] = p.locate()
            except Exception as ex:        # noqa: BLE001
                out['not_found'] = str(ex)
                return out
            out['status'] = p.status()
            if out['game'].valid:
                out['problems'] = p.check(write=True, components=())
                out['version_match'] = p.version_match() if self.src.krp else None
            return out
        self.start('refresh', work)

    def done_refresh(self, rep):
        self.status = rep
        g = rep.get('game')
        info = rep.get('info') or {}
        tm = info.get('text') or {}
        if not g:
            self.sv['dir'].set(rep.get('not_found') or '찾지 못했습니다.')
            self.sv['ver'].set('-')
            self.sv['state'].set('-')
            self.sv['problems'].set('게임 폴더를 자동으로 찾지 못했습니다. [폴더 직접 선택…]으로 Madden27.exe가 있는 폴더를 고르세요.')
            self.sv['data'].set(self.data_text())
            self.log('게임 폴더를 찾지 못했습니다.')
            self.auto_step('refresh', game=None)
            return
        from krpatch.gamedir import STORE_NAMES
        how = '자동으로 찾음: %s' % STORE_NAMES.get(g.source, g.source) if g.source != 'game-dir' else '직접 지정'
        if g.source == 'game-dir' and (g.store or '').lower() == 'steam':
            how += ', 스팀판'
        self.sv['dir'].set('%s\n(%s)' % (g.game_dir, how))
        if not g.valid:
            self.sv['ver'].set('-')
            self.sv['state'].set('-')
            self.sv['problems'].set('Madden NFL 27 게임 폴더가 아닙니다(Madden27.exe와 Data\\Win32\\superbundlelayout가 있어야 함). '
                                    '다른 폴더를 고르세요.')
            self.log('게임 폴더가 아님: %s' % g.game_dir)
            self.auto_step('refresh', game=g.as_dict())
            return
        v = g.game_version or '알 수 없음'
        if g.buildid:
            v += ' (스팀 빌드 %s)' % g.buildid
        vm = rep.get('version_match')
        tv = tm.get('game_version') or tm.get('target_build')
        if vm is True:
            v += '\n이 패치를 시험한 버전과 같습니다.'
        elif vm is False:
            v += '\n이 패치를 시험한 버전(%s)과 다릅니다. 막지 않고 맞는 곳만 적용합니다.' % tv
        elif tv:
            v += '\n버전을 확인하지 못했습니다. 파일 내용으로 맞는 곳만 적용합니다.'
        self.sv['ver'].set(v)
        self.sv['state'].set(self.state_text(rep.get('status') or {}))
        self.sv['data'].set(self.data_text())
        probs = [p for p in rep.get('problems') or [] if p.code not in ('version',)]
        texts = ['• ' + p.text for p in probs]
        if self.other_user:
            texts.insert(0, '• 로그인한 계정과 다른 관리자 계정으로 실행됐습니다. 자막·오버레이가 지금 계정에는 설치되지 않습니다.')
        self.sv['problems'].set('\n'.join(texts) or '없음')
        self.lbl_problems.configure(style='Err.TLabel' if texts else 'Ok.TLabel')
        self.log('게임 폴더: %s (%s, 버전 %s)' % (g.game_dir, how, g.game_version or '알 수 없음'))
        for p in probs:
            self.log('  확인 사항: ' + p.text)
        self.auto_step('refresh', game=g.as_dict(), problems=[(p.level, p.code) for p in probs])

    def state_text(self, st):
        d = st.get('installed') or {}
        s = d.get('status')
        comps = d.get('components') or {}
        if st.get('journal'):
            pre = '지난번 작업이 중간에 멈췄습니다. 설치나 제거를 시작하면 먼저 그 구간을 원래대로 돌려놓습니다.\n'
        else:
            pre = ''
        if not d or s in (None, 'uninstalled'):
            return pre + '설치 기록 없음 (처음 설치)'
        t = comps.get('text') or {}
        c = comps.get('captions') or {}
        parts = []
        if t.get('installed'):
            parts.append('글자 %s곳' % fmt((t.get('applied') or 0) + (t.get('already') or 0)))
        if c.get('installed'):
            parts.append('자막 표식 %s곳' % fmt((c.get('applied') or 0) + (c.get('already') or 0)))
        if (comps.get('overlay') or {}).get('installed'):
            parts.append('오버레이')
        name = {'installed': '설치됨', 'partial': '일부만 설치됨', 'installing': '설치가 끝나지 않음'}.get(s, s)
        return pre + '%s (%s, 설치기 %s)%s' % (name, d.get('updated', ''), d.get('installer_version', '?'),
                                             ('\n' + ', '.join(parts)) if parts else '')

    def data_text(self):
        s = self.src
        out = []
        out.append('글자: text.krp %s' % (mb(os.path.getsize(s.krp)) if s.krp else '없음'))
        out.append('자막: captions.wmx %s' % (mb(os.path.getsize(s.wmx)) if s.wmx else '없음 → 글자 한글화만 설치'))
        if s.from_install:
            out.append('(설치된 사본에서 실행 중: 프로그램은 다시 복사하지 않음)')
        return ' · '.join(out[:2]) + ('\n' + out[2] if len(out) > 2 else '')

    # ================================================================== page: components
    def build_components(self, f):
        ttk, tk = self.ttk, self.tk
        ttk.Label(f, text='설치할 구성 요소', style='S.TLabel').pack(anchor='w', pady=(0, 6))
        self.cv = {k: tk.BooleanVar(value=v) for k, v in
                   (('text', True), ('captions', True), ('overlay', True), ('startup', True), ('shortcut', True))}
        self.cb = {}

        def item(key, title, desc, extra=None):
            fr = ttk.Frame(f)
            fr.pack(fill='x', pady=(2, 4))
            cb = ttk.Checkbutton(fr, text=title, variable=self.cv[key], command=self.on_comp_change)
            cb.pack(anchor='w')
            self.cb[key] = cb
            lbl = ttk.Label(fr, text=desc, wraplength=self.px(720), justify='left', style='Small.TLabel')
            lbl.pack(anchor='w', padx=(24, 0))
            if extra:
                ttk.Label(fr, text=extra, wraplength=self.px(720), justify='left', style='Small.TLabel').pack(anchor='w', padx=(24, 0))
            return lbl
        self.d_text = item('text', '게임 글자 한글화 (항상 설치)',
                           '메뉴·설정·프랜차이즈·슈퍼스타 대사·경기 화면 글자·튜토리얼 그림 등. 시험한 원본과 같은 곳만 바꿉니다.')
        self.d_cap = item('captions', '중계 해설 자막',
                          '경기 중 해설 음성에 맞춰 한글 자막을 화면에 띄웁니다. 게임 파일에 자막 표식을 넣고 자막 프로그램을 설치합니다.')
        self.d_ov = item('overlay', '화면 번역 오버레이 (실험적 기능)', OVERLAY_DESC, OVERLAY_KEYS)
        ttk.Separator(f).pack(fill='x', pady=4)
        self.d_start = item('startup', 'Windows 시작 시 자동 대기',
                            '로그인하면 작은 대기 프로그램이 켜져 있다가, 게임이 뜨면 자막(과 오버레이)을 띄우고 게임이 끝나면 함께 끕니다. '
                            '어떤 스토어에서 게임을 켜도 자막이 뜹니다.')
        self.d_short = item('shortcut', '바탕화면 바로가기 "%s"' % SHORTCUT_NAME, '')
        ttk.Separator(f).pack(fill='x', pady=4)
        self.comp_where = self.wrap(f, '', 'Small.TLabel')
        bb = ttk.Frame(f)
        bb.pack(fill='x', side='bottom', pady=(8, 0))
        ttk.Button(bb, text='< 뒤로', command=lambda: self.show('start'), width=10).pack(side='left')
        ttk.Button(bb, text='닫기', command=self.on_close, width=10).pack(side='right')
        ttk.Button(bb, text='확인하기 >', style='Big.TButton', command=self.do_scan, width=12).pack(side='right', padx=6)

    def show_components(self):
        s = self.src
        g = (self.status or {}).get('game')
        steam = bool(g and (g.source == 'steam' or g.acf or (g.store or '').lower() == 'steam'))
        self.cb['text'].configure(state='disabled')
        self.cv['text'].set(bool(s.krp))
        if not s.krp:
            self.d_text.configure(text='data 폴더에 text.krp가 없어 글자 한글화는 설치할 수 없습니다.')
        cap_ok = bool(s.wmx) and s.can_captions_app()
        if not cap_ok:
            self.cv['captions'].set(False)
            self.cb['captions'].configure(state='disabled')
            why = ('data 폴더에 captions.wmx가 없어 설치할 수 없습니다. 글자 한글화만 설치합니다.' if not s.wmx else
                   'data 폴더에 %s가 없어 설치할 수 없습니다.' % CAPTIONS_ZIP)
            self.d_cap.configure(text=why, style='Warn.TLabel')
        if not s.can_overlay():
            self.cv['overlay'].set(False)
            self.cb['overlay'].configure(state='disabled')
            self.d_ov.configure(text='오버레이 파일(%s)이 없어 설치할 수 없습니다.' % OVERLAY_ZIP, style='Warn.TLabel')
        elif not self.auto_mode and getattr(self, '_ov_init', None) is None:
            # 기본 켬. 다시 설치할 때는 지난번 선택을 따름(프로그램은 설치됐는데 오버레이가 없으면 끔)
            comps = ((((self.status or {}).get('status') or {}).get('installed') or {}).get('components') or {})
            if comps.get('programs') and not (comps.get('overlay') or {}).get('installed') and not s.inst_overlay:
                self.cv['overlay'].set(False)
        self._ov_init = True
        self.d_short.configure(text=('바로가기를 누르면 대기 프로그램이 켜지고 스팀으로 게임도 켭니다.' if steam else
                                     '바로가기를 누르면 대기 프로그램이 켜집니다. 게임은 평소처럼 직접 실행하세요.'))
        self.comp_where.configure(text='설치 위치: 프로그램 %s\n설정·기록·원본 백업: %s'
                                  % (prog_root(), user_root()))
        if self.auto_mode:
            comps = set(self.args.auto_components.split(','))
            self.cv['captions'].set(cap_ok and 'captions' in comps)
            self.cv['overlay'].set(s.can_overlay() and 'overlay' in comps)
            self.cv['startup'].set(not self.args.auto_no_startup)
            self.cv['shortcut'].set(not self.args.auto_no_shortcut)
        self.on_comp_change()
        self.show('components')
        if self.auto_mode:
            self.root.after(300, lambda: (self.snap('components'), self.do_scan()))

    def on_comp_change(self):
        need = self.cv['captions'].get() or self.cv['overlay'].get()
        for k in ('startup', 'shortcut'):
            self.cb[k].configure(state='normal' if need else 'disabled')

    def opts(self):
        need = self.cv['captions'].get() or self.cv['overlay'].get()
        return dict(text=self.cv['text'].get() and bool(self.src.krp), captions=self.cv['captions'].get(),
                    overlay=self.cv['overlay'].get(), startup=self.cv['startup'].get() and need,
                    shortcut=self.cv['shortcut'].get() and need)

    # ================================================================== page: scan summary
    def build_scan(self, f):
        ttk = self.ttk
        ttk.Label(f, text='확인 결과 (게임 파일은 아직 바꾸지 않았습니다)', style='S.TLabel').pack(anchor='w', pady=(0, 4))
        self.sc_stage = self.tk.StringVar(value='')
        ttk.Label(f, textvariable=self.sc_stage).pack(anchor='w')
        self.sc_bar = ttk.Progressbar(f, mode='determinate', maximum=100)
        self.sc_bar.pack(fill='x', pady=(2, 6))
        self.sc_text = self.tk.Text(f, height=18, wrap='word', font=('Malgun Gothic', 10), relief='flat',
                                    background=self.root.cget('background'))
        self.sc_text.pack(fill='both', expand=True)
        self.sc_text.tag_configure('h', font=('Malgun Gothic', 10, 'bold'))
        self.sc_text.tag_configure('err', foreground='#b00020', font=('Malgun Gothic', 10, 'bold'))
        self.sc_text.tag_configure('warn', foreground='#8a4b00')
        self.sc_text.tag_configure('small', font=('Malgun Gothic', 9), foreground='#444444')
        bb = ttk.Frame(f)
        bb.pack(fill='x', side='bottom', pady=(8, 0))
        self.b_scan_back = ttk.Button(bb, text='< 뒤로', command=lambda: self.show('components'), width=10)
        self.b_scan_back.pack(side='left')
        ttk.Button(bb, text='닫기', command=self.on_close, width=10).pack(side='right')
        self.b_install = ttk.Button(bb, text='설치', style='Big.TButton', command=self.do_install, width=12)
        self.b_install.pack(side='right', padx=6)

    def put_text(self, widget, parts):
        widget.configure(state='normal')
        widget.delete('1.0', 'end')
        for t, tag in parts:
            widget.insert('end', t, tag or ())
        widget.configure(state='disabled')

    def ok_other_user(self, what):
        """다른 관리자 계정이면 분명히 알리고 묻는다(기본: 멈춤)."""
        if not self.other_user or self.auto_mode:
            return True
        from tkinter import messagebox
        go = messagebox.askyesno('다른 계정으로 실행됨', '%s\n\n그래도 %s할까요?' % (OTHER_USER_TEXT, what), icon='warning',
                                 default='no', parent=self.root)
        self.log('다른 관리자 계정 안내: %s' % ('계속하기로 함' if go else '멈춤'))
        return go

    def do_scan(self):
        if self.busy or not self.ok_other_user('설치'):
            return
        o = self.opts()
        comps = tuple(c for c in ('text', 'captions') if o[c])
        self.scan_res = None
        self.show('scan')
        self.sc_bar.configure(value=0)
        self.sc_stage.set('게임 파일 상태를 읽는 중… (몇 초~수십 초)')
        self.put_text(self.sc_text, [('', None)])
        self.log('확인: 구성 요소 %s' % ', '.join(k for k, v in o.items() if v))

        def work():
            p = self.make_patcher()
            out = dict(opts=o, components=comps)
            probs = p.check(write=True, components=comps)
            out['problems'] = [(x.level, x.code, x.text) for x in probs]
            out['errors'] = [x.text for x in probs if x.level == 'error']
            if not out['errors'] and comps:
                out['scan'] = p.scan(components=comps)
            out['space'] = self.space_needed(o, p)
            return out
        self.start('scan', work)

    def space_needed(self, o, p):
        """program files + data copy on the %LOCALAPPDATA% drive."""
        s = self.src
        prog = 0
        if not s.from_install:
            import zipfile
            if (o['captions'] or o['overlay']) and s.captions_zip:
                prog += sum(i.file_size for i in zipfile.ZipFile(s.captions_zip).infolist())
            if o['overlay'] and s.overlay_zip:
                prog += sum(i.file_size for i in zipfile.ZipFile(s.overlay_zip).infolist())
            if getattr(sys, 'frozen', False):
                for root, _, files in os.walk(app_dir()):
                    if os.path.relpath(root, app_dir()).split(os.sep)[0] in ('data', 'licenses'):
                        continue
                    prog += sum(os.path.getsize(os.path.join(root, fn)) for fn in files)
                prog += sum(os.path.getsize(x) for x in (s.krp, s.wmx) if x)
        try:
            from krpatch import sysinfo
            free = sysinfo.free_bytes(local_appdata())
        except Exception:      # noqa: BLE001
            free = None
        return dict(programs=prog, free=free)

    def done_scan(self, out):
        self.scan_res = out
        self.sc_bar.configure(value=100)
        self.sc_stage.set('')
        P = []
        o = out['opts']
        if out['errors']:
            P.append(('설치할 수 없습니다\n', 'err'))
            for t in out['errors']:
                P.append(('• %s\n' % t, 'err'))
            P.append(('\n', None))
        for lv, code, t in out['problems']:
            if lv != 'error' and code not in ('no_captions',) or (code == 'no_captions' and o['captions']):
                P.append(('• %s\n' % t, 'warn'))
        sc = out.get('scan') or {}
        t = sc.get('text')
        if o['text'] and t:
            P.append(('\n게임 글자 한글화\n', 'h'))
            if t.get('missing_data'):
                P.append(('  데이터 없음\n', 'warn'))
            else:
                P.append(('  쓸 곳 %s · 이미 적용 %s · 건너뜀 %s  (전체 %s)\n' % (fmt(t.get('applied')), fmt(t.get('already')),
                                                                     fmt(t.get('skipped_total')), fmt(t.get('total'))), None))
                if t.get('upgraded') or t.get('old_undone'):
                    P.append(('  이전 판의 한글 %s곳을 원본으로 되돌린 뒤 새 한글로 바꿉니다.\n' % fmt(t.get('old_undone')), 'small'))
                for k, n in sorted((t.get('skipped') or {}).items(), key=lambda kv: -kv[1]):
                    P.append(('    건너뜀 %s곳: %s\n' % (fmt(n), SKIP_KO.get(k, k)), 'small'))
                if t.get('relocated'):
                    P.append(('  게임 업데이트로 옮겨진 데이터 %s곳을 찾아 따라갑니다.\n' % fmt(t['relocated']), 'small'))
                if t.get('stranded_to_revert'):
                    P.append(('  짝이 맞지 않게 된 예전 한글 %s곳은 원본(영어)으로 되돌립니다(□ 방지).\n' % fmt(t['stranded_to_revert']), 'warn'))
                if t.get('base_ok') is False:
                    P.append(('  기반 글꼴 데이터가 시험한 원본과 달라 글자 한글화를 적용할 수 없습니다. 무결성 검사 또는 새 버전이 필요합니다.\n', 'err'))
                if t.get('applied'):
                    P.append(('  설치 때 한글 데이터를 이 PC에서 만듭니다(보통 3~5분, PC에 따라 다름).\n', 'small'))
        c = sc.get('captions')
        if o['captions'] and c:
            P.append(('\n중계 해설 자막 (게임 파일의 자막 표식)\n', 'h'))
            if c.get('missing_data'):
                P.append(('  데이터 없음\n', 'warn'))
            elif c.get('error'):
                P.append(('  확인 실패: %s\n' % c['error'], 'err'))
            else:
                P.append(('  쓸 곳 %s · 이미 적용 %s · 건너뜀 %s  (전체 %s)\n' % (fmt(c.get('pre')), fmt(c.get('post')),
                                                                     fmt(c.get('other')), fmt(c.get('total'))), None))
                miss = (c.get('summary') or {}).get('missing') or 0
                if miss:
                    P.append(('    건너뜀 중 %s곳: 해당 게임 파일이 없음(설치되지 않은 데이터 묶음)\n' % fmt(miss), 'small'))
                if c.get('relocated'):
                    P.append(('  옮겨진 데이터 %s곳을 따라갑니다.\n' % fmt(c['relocated']), 'small'))
        P.append(('\n프로그램\n', 'h'))
        lines = []
        if o['captions']:
            lines.append('자막 프로그램')
        if o['overlay']:
            lines.append('화면 번역 오버레이(실험적)')
        if o['captions'] or o['overlay']:
            lines.append('대기 프로그램' + (' + Windows 시작 시 자동 대기' if o['startup'] else ''))
        if o['shortcut']:
            lines.append('바탕화면 바로가기 "%s"' % SHORTCUT_NAME)
        P.append(('  %s\n' % (', '.join(lines) or '없음'), None))
        sp = out.get('space') or {}
        if sp.get('programs'):
            P.append(('  설치 위치 %s (약 %s)\n' % (prog_root(), mb(sp['programs'])), 'small'))
        need = (sp.get('programs') or 0) + (320 << 20 if (t or {}).get('applied') else 0)
        if sp.get('free') is not None:
            P.append(('  필요한 공간 약 %s (원본 백업 포함) / 남은 공간 %s\n' % (mb(need), mb(sp['free'])),
                      'err' if sp['free'] < need else 'small'))
        P.append(('\n' + RISK_TEXT + ' 설치 중에는 이 창을 닫거나 PC를 끄지 마세요(꺼져도 다음 실행 때 원래대로 돌려놓습니다).\n',
                  'warn'))
        self.put_text(self.sc_text, P)
        self.log('확인 완료%s' % (': 설치할 수 없음' if out['errors'] else ''))
        self.auto_results['steps'].append(dict(op='scan', errors=out['errors'], problems=out['problems'],
                                               text=(t or {}) and {k: v for k, v in t.items() if k not in ('per_plan', 'scan_stats')},
                                               captions=c))
        if self.auto_mode:
            self.root.after(200, lambda: (self.snap('scan'), self.auto_after_scan()))

    def auto_after_scan(self):
        if self.scan_res and self.scan_res.get('errors'):
            self.auto_finish(True)
        else:
            self.do_install()

    # ================================================================== page: progress
    def build_progress(self, f):
        ttk = self.ttk
        self.pg_title = ttk.Label(f, text='설치 중', style='S.TLabel')
        self.pg_title.pack(anchor='w')
        self.wrap(f, '끝날 때까지 이 창을 닫거나 PC를 끄지 마세요. 게임·런처를 켜지 마세요. '
                     '(취소하면 쓰던 묶음까지만 마치고 멈춥니다. 다시 설치하면 이어서 하고, 제거하면 되돌립니다.)', 'Small.TLabel',
                  pady=(2, 8))
        self.pg_stage = self.tk.StringVar(value='')
        ttk.Label(f, textvariable=self.pg_stage).pack(anchor='w')
        self.pg_bar = ttk.Progressbar(f, mode='determinate', maximum=100)
        self.pg_bar.pack(fill='x', pady=(2, 6))
        bb = ttk.Frame(f)
        bb.pack(fill='x', pady=(4, 0))
        self.b_cancel = ttk.Button(bb, text='취소', command=self.on_cancel, width=10)
        self.b_cancel.pack(side='right')

    def on_cancel(self):
        if self.busy not in ('install', 'uninstall'):
            return
        from tkinter import messagebox
        if self.auto_mode or messagebox.askyesno('취소', '작업을 취소할까요?\n쓰고 있는 묶음까지 마친 뒤 멈춥니다.', parent=self.root):
            self.cancel.set()
            self.log('취소를 요청했습니다…')
            self.b_cancel.configure(state='disabled')

    # ================================================================== install
    def do_install(self):
        if self.busy or not self.scan_res or self.scan_res.get('errors'):
            return
        o = dict(self.scan_res['opts'])
        comps = self.scan_res['components']
        game = (self.status or {}).get('game')
        self.pg_title.configure(text='설치 중')
        self.pg_bar.configure(value=0)
        self.pg_stage.set('')
        self.show('progress')
        self.log('== 설치 시작 ==')
        self.pending_delete = None
        font_path = os.path.join(user_root(), 'fonts', CAPTION_FONT_NAME) if o['captions'] else None

        def work():
            from concurrent.futures.process import BrokenProcessPool
            res = None
            p = self.make_patcher()
            self.patcher = p
            if comps:
                try:
                    try:
                        res = p.install(components=comps, caption_font_path=font_path)
                    except (BrokenProcessPool, OSError) as ex:
                        spawn_fail = isinstance(ex, BrokenProcessPool) or getattr(ex, 'winerror', None) in (5, 740, 1260)
                        if not spawn_fail or p.jobs == 1:
                            raise
                        self.q.put(('log', '작업 프로세스를 시작하지 못했습니다(%s). 한 개씩 다시 만듭니다(더 오래 걸립니다).' % ex))
                        p = self.make_patcher()
                        p.jobs = 1
                        self.patcher = p
                        res = p.install(components=comps, caption_font_path=font_path)
                except BaseException:
                    # cancel / error: the core leaves its temporary build folder (several hundred MB) behind
                    clean_work(p.paths)
                    raise
            else:
                res = dict(action='installed', components=[], message=dict(code='complete', level='ok', title='설치 완료',
                                                                           text='설치 완료'))
            res['caption_font_path'] = font_path
            self.q.put(('log', '마무리: 프로그램·바로가기·설정'))
            fin = Finisher(self.src, o, game, lambda t: self.q.put(('log', t)),
                           lambda s, d, t: self.q.put(('progress', s, d, t)), self.cancel)
            fin.run(res)
            res['programs'] = fin.steps
            res['programs_failed'] = fin.failed()
            res['programs_cancelled'] = fin.cancelled
            res['ocr'] = fin.ocr
            return res
        self.start('install', work)

    def done_install(self, res):
        self.result, self.result_op = res, 'install'
        self.log('== 설치 끝 (%.0f초) ==' % (res.get('secs') or 0))
        self.show_result()

    def on_cancelled(self, op, msg, res):
        self.log('== %s ==' % msg)
        self.result, self.result_op = dict(res or {}), op
        self.result['cancelled'] = msg
        self.show_result()

    def on_error(self, op, msg):
        if op == 'refresh':
            self.sv['state'].set('확인 불가')
            self.alert('error', '확인 실패', msg)
            self.auto_step('refresh', error=msg)
            if self.auto_mode:
                self.auto_finish(True)
            return
        if op == 'scan':
            self.scan_res = dict(errors=[msg], problems=[], opts=self.opts(), components=())
            self.put_text(self.sc_text, [('확인하지 못했습니다\n', 'err'), (msg + '\n', 'err')])
            self.sc_stage.set('')
            self.alert('error', '확인 실패', msg)
            if self.auto_mode:
                self.auto_finish(True)
            return
        self.result, self.result_op = dict(error=msg), op
        self.alert('error', '%s 실패' % ('설치' if op == 'install' else '제거'), msg)
        self.show_result()

    # ================================================================== page: result
    def build_result(self, f):
        ttk = self.ttk
        self.rs_title = ttk.Label(f, text='', style='H.TLabel')
        self.rs_title.pack(anchor='w')
        self.rs_text = self.wrap(f, '', None, pady=(2, 6))
        self.rs_table = ttk.Frame(f)
        self.rs_table.pack(fill='x', pady=(0, 4))
        from tkinter import scrolledtext
        self.rs_more = scrolledtext.ScrolledText(f, height=8, wrap='word', font=('Malgun Gothic', 9), relief='flat',
                                                 background=self.root.cget('background'))
        self.rs_more.pack(fill='both', expand=True)
        self.rs_more.tag_configure('h', font=('Malgun Gothic', 9, 'bold'))
        self.rs_more.tag_configure('err', foreground='#b00020')
        self.rs_more.tag_configure('warn', foreground='#8a4b00')
        self.rs_more.tag_configure('ok', foreground='#1b6e20')
        bb = ttk.Frame(f)
        bb.pack(fill='x', side='bottom', pady=(6, 0))
        self.b_record = ttk.Button(bb, text='설치 기록 저장…', command=self.on_record)
        self.b_record.pack(side='left')
        self.b_testcap = ttk.Button(bb, text='자막 시험', command=self.on_test_caption)
        self.b_testcap.pack(side='left', padx=6)
        ttk.Button(bb, text='닫기', command=self.on_close, width=10).pack(side='right')
        self.b_home = ttk.Button(bb, text='처음 화면', command=self.go_home, width=10)
        self.b_home.pack(side='right', padx=6)

    def go_home(self):
        self.show('start')
        self.refresh()

    def table(self, rows):
        for w in self.rs_table.winfo_children():
            w.destroy()
        ttk = self.ttk
        for r, row in enumerate(rows):
            for c, v in enumerate(row):
                ttk.Label(self.rs_table, text=v, font=('Malgun Gothic', 10, 'bold') if r == 0 or c == 0 else None
                          ).grid(row=r, column=c, sticky='w' if c == 0 else 'e', padx=(0 if c == 0 else 14, 0), pady=1)

    def show_result(self):
        res = self.result or {}
        op = self.result_op
        msg = res.get('message') or {}
        installing = op == 'install'
        if res.get('error'):
            title, text, level = ('설치 실패' if installing else '제거 실패'), res['error'], 'error'
        elif res.get('cancelled'):
            title, text, level = '취소됨', res['cancelled'], 'warn'
        else:
            title, text, level = msg.get('title') or '완료', msg.get('text') or '', msg.get('level') or 'ok'
            bad = res.get('programs_failed')
            if installing and bad:
                level = 'error' if level == 'error' else 'warn'
                title = '게임은 적용, 프로그램은 %s' % ('취소됨' if res.get('programs_cancelled') else '일부 실패')
                text = '게임 파일: %s  프로그램: %s. 아래 ✗ 줄을 보고 이 설치기를 다시 실행하세요.' % (text, ', '.join(bad))
        self.rs_title.configure(text=title, foreground={'ok': '#1b6e20', 'warn': '#8a4b00'}.get(level, '#b00020'))
        self.rs_text.configure(text=text)
        t = res.get('text') or {}
        c = res.get('captions') or {}
        if installing:
            rows = [('', '적용', '이미 적용', '건너뜀', '되돌림')]
            if t.get('selected') and not t.get('missing_data'):
                rows.append(('게임 글자', fmt(t.get('applied')), fmt(t.get('already')), fmt(t.get('skipped_total')),
                             fmt(t.get('reverted_stranded'))))
            if c.get('selected') and not c.get('missing_data'):
                rows.append(('자막 표식', fmt(c.get('applied')), fmt(c.get('already')), fmt(c.get('skipped')), '-'))
        else:
            rows = [('', '되돌림', '남김', '확인 못 함')]
            if t.get('selected'):
                rows.append(('게임 글자', fmt(t.get('restored')), fmt((t.get('kept') or 0) + (t.get('no_backup') or 0)),
                             fmt(t.get('unknown'))))
            if c.get('selected') and not c.get('missing_data'):
                rows.append(('자막 표식', fmt(c.get('reverted')), fmt(c.get('masked_no_backup')) if not c.get('error') else '확인 필요',
                             fmt(c.get('unknown'))))
        self.table(rows if len(rows) > 1 else [])
        P = []
        if not installing and msg.get('code') == 'unverified':
            P.append(('다음에 할 일\n', 'h'))
            P.append(('  1) 스토어에서 게임 파일 무결성 검사를 합니다.\n  2) 이 설치기의 제거 화면에서 "무결성 검사를 방금 마쳤습니다"를 체크하고 '
                      '다시 제거하면 백업과 설치기 사본까지 정리합니다.\n', 'warn'))
        if installing and t.get('skipped'):
            P.append(('건너뛴 이유\n', 'h'))
            for k, n in sorted(t['skipped'].items(), key=lambda kv: -kv[1]):
                P.append(('  %s곳: %s\n' % (fmt(n), SKIP_KO.get(k, k)), None))
        if installing and (t.get('relocated') or c.get('relocated')):
            P.append(('옮겨진 데이터를 따라간 곳: 글자 %s, 자막 %s\n' % (fmt(t.get('relocated')), fmt(c.get('relocated'))), None))
        if installing and 'caption_font' in res:
            P.append(('자막 글꼴: %s\n' % ('게임 글꼴로 만들었습니다' if res.get('caption_font') else
                                         '만들지 못해 맑은 고딕으로 표시합니다'), 'ok' if res.get('caption_font') else 'warn'))
        ocr = res.get('ocr')
        if ocr and ocr.get('code') != 0:            # shown before the step list so it is not below the fold
            P.append(('\n화면 번역 오버레이: 영어 문자 인식(OCR) 안내 (설치는 계속됐습니다)\n', 'h'))
            P.append((ocr['text'] + '\n' + (ocr.get('howto') or OCR_HOWTO) + '\n', 'warn'))
        steps = res.get('programs') or res.get('removed') or []
        if steps:
            P.append(('\n마무리\n' if installing else '\n프로그램\n', 'h'))
            for s in steps:
                txt = s['text'] if s['name'] != '영어 문자 인식(OCR)' or s['status'] == 'ok' else '없음 (위 안내 참고)'
                P.append(('  %s %s: %s\n' % ({'ok': '✓', 'fail': '✗'}.get(s['status'], '-'), s['name'], txt),
                          {'ok': 'ok', 'fail': 'err'}.get(s['status'])))
        if installing and not res.get('error') and not res.get('cancelled'):
            have_helper = any(s['name'] == '대기 프로그램' and s['status'] == 'ok' for s in steps) or \
                os.path.isfile(os.path.join(prog_root(), 'helper', 'MaddenKR_Helper.exe'))
            if have_helper and not res.get('programs_failed'):
                opts = (self.scan_res or {}).get('opts') or {}
                how = []
                on = any(s['name'] == '대기 프로그램 켜기' and s['status'] == 'ok' for s in steps)
                if on:
                    how.append('대기 프로그램이 켜져 있으니 게임을 그냥 켜면 됩니다')
                if opts.get('shortcut') and not on:
                    how.append('바탕화면의 "%s" 바로가기로 시작하세요' % SHORTCUT_NAME)
                if opts.get('startup'):
                    how.append('다음 로그인부터는 자동으로 대기합니다')
                P.append(('\n프로그램 설치 완료 — %s. 게임이 업데이트되면 이 설치기를 다시 실행하세요.\n'
                          % ', '.join(how or ['바로가기나 대기 프로그램을 켠 뒤 게임을 실행하세요']), 'h'))
        if not installing and not res.get('error'):
            pg = getattr(self, 'purged', None)
            P.append(('\n설정·기록: %s\n' % ('지웠습니다' if pg else '남겨 두었습니다 (%s)' % user_root() if pg is None else
                                          '일부를 지우지 못했습니다 (%s)' % user_root()), None if pg is not False else 'warn'))
        self.put_text(self.rs_more, P)
        cap_exe = os.path.join(prog_root(), 'captions', 'MaddenKR_Captions.exe')
        self.b_testcap.configure(state='normal' if installing and os.path.isfile(cap_exe) else 'disabled')
        self.b_record.configure(state='normal' if self.patcher else 'disabled')
        self.b_record.configure(text='설치 기록 저장…' if installing else '제거 기록 저장…')
        self.show('result')
        self.auto_results['steps'].append(dict(op=op, result=res))
        if self.auto_mode:
            self.root.after(300, self.auto_after_result)

    def on_record(self):
        import time
        from tkinter import filedialog
        if self.auto_mode:
            path = os.path.join(self.args.shots or user_root(), 'record_%s_%s.json' % (self.result_op, time.strftime('%H%M%S')))
        else:
            desk = desktop_dir()
            path = filedialog.asksaveasfilename(parent=self.root, title='설치 기록 저장', defaultextension='.json',
                                                initialdir=desk if desk and os.path.isdir(desk) else None,
                                                initialfile='MaddenKR_설치기록_%s.json' % time.strftime('%Y%m%d_%H%M%S'),
                                                filetypes=[('JSON 파일', '*.json')])
            if not path:
                return
        try:
            res = dict(self.result or {})
            res['gui_log'] = [mask_user(x) for x in self.lines[-400:]]
            self.patcher.save_record(path, res)
            self.log('기록을 저장했습니다: %s' % path)
            if self.auto_mode:
                self.auto_results['record'] = path
        except Exception as ex:      # noqa: BLE001
            self.alert('error', '기록 저장', '기록을 저장하지 못했습니다: %s' % ex)

    def on_test_caption(self):
        exe = os.path.join(prog_root(), 'captions', 'MaddenKR_Captions.exe')
        try:
            how = launch_unelevated(exe, ['--test-caption'])
            self.log('자막 시험을 띄웠습니다(8초 동안 화면에 시험 자막%s).' % (', 일반 권한' if how == 'explorer' else ''))
            if self.auto_mode:
                self.auto_results['test_caption'] = how
        except OSError as ex:
            self.alert('error', '자막 시험', '자막 프로그램을 띄우지 못했습니다: %s' % ex)

    # ================================================================== page: uninstall
    def build_uninstall(self, f):
        ttk = self.ttk
        ttk.Label(f, text='한글 패치 제거 (원본으로 되돌리기)', style='S.TLabel').pack(anchor='w', pady=(0, 6))
        self.wrap(f, '• 게임 글자: 지금 우리 결과가 들어 있는 곳만 백업한 원본으로 되돌립니다. 게임 업데이트로 바뀐 곳은 건드리지 않습니다.\n'
                     '• 중계 자막 표식: 우리 결과와 같은 곳만 원본으로 되돌립니다(자막 데이터 captions.wmx 필요).\n'
                     '• 자막 프로그램·대기 프로그램·오버레이, Windows 시작 등록, 바로가기를 지웁니다.', pady=(0, 6))
        self.un_info = self.wrap(f, '', 'Small.TLabel', pady=(0, 6))
        self.un_purge = self.tk.BooleanVar(value=False)
        ttk.Checkbutton(f, text='설정과 기록도 삭제 (자막 모양 설정, 오버레이 기록, 설치 기록·로그)',
                        variable=self.un_purge).pack(anchor='w', pady=(4, 0))
        self.wrap(f, '체크하지 않으면 %s 아래의 설정·기록을 남겨 둡니다(다시 설치하면 그대로 씀).' % user_root(), 'Small.TLabel',
                  padx=(24, 0))
        self.un_verified = self.tk.BooleanVar(value=False)
        ttk.Checkbutton(f, text='게임 파일 무결성 검사를 방금 마쳤습니다 (확인 못 한 곳이 있어도 백업과 설치기 사본까지 정리)',
                        variable=self.un_verified).pack(anchor='w', pady=(6, 0))
        self.wrap(f, '\n완전히 원래대로 돌리는 다른 방법: ' + INTEGRITY_HOWTO.replace('\n', '  /  '), 'Small.TLabel')
        bb = ttk.Frame(f)
        bb.pack(fill='x', side='bottom', pady=(8, 0))
        self.b_un_back = ttk.Button(bb, text='< 뒤로', command=lambda: self.show('start'), width=10)
        self.b_un_back.pack(side='left')
        ttk.Button(bb, text='닫기', command=self.on_close, width=10).pack(side='right')
        self.b_un_go = ttk.Button(bb, text='제거 시작', style='Big.TButton', command=self.do_uninstall, width=12)
        self.b_un_go.pack(side='right', padx=6)

    def show_uninstall(self):
        st = ((self.status or {}).get('status') or {}).get('installed') or {}
        cap = (st.get('components') or {}).get('captions') or {}
        wmx = self.src.wmx_for_uninstall()
        lines = ['게임 폴더: %s' % ((self.status or {}).get('game').game_dir if (self.status or {}).get('game') else '-')]
        if wmx:
            lines.append('자막 데이터: %s' % wmx)
        elif cap.get('installed'):
            lines.append('주의: 자막 데이터(captions.wmx)가 없어 자막 표식은 되돌리지 못합니다. 받은 압축 파일의 설치기로 제거하세요.')
        self.un_info.configure(text='\n'.join(lines))
        if self.auto_mode:
            self.un_purge.set(self.args.auto_purge)
        self.show('uninstall')
        if self.auto_mode:
            self.root.after(300, lambda: (self.snap('uninstall'), self.do_uninstall()))

    def do_uninstall(self):
        if self.busy or not self.ok_other_user('제거'):
            return
        verified = self.un_verified.get()
        purge = self.un_purge.get()
        if not self.auto_mode:
            from tkinter import messagebox
            if not messagebox.askyesno('제거 확인', '한글 패치를 제거하고 원본으로 되돌릴까요?%s' %
                                       ('\n설정과 기록도 삭제합니다.' if purge else ''), parent=self.root):
                return
        self.pg_title.configure(text='제거 중')
        self.pg_bar.configure(value=0)
        self.pg_stage.set('')
        self.purged = None
        self.show('progress')
        self.log('== 제거 시작 ==')
        wmx = self.src.wmx_for_uninstall()

        def work():
            # stop the helper first (it may start the caption program while we work)
            exe = os.path.join(prog_root(), 'helper', 'MaddenKR_Helper.exe')
            was_on = helper_running()
            if os.path.isfile(exe) and was_on:
                self.q.put(('progress', 'stop', 0, 1))
                run_quiet([exe, '--stop'], timeout=30)
            p = self.make_patcher(wmx_path=wmx or '')
            self.patcher = p
            try:
                res = p.uninstall(components=('text', 'captions'), verified=verified)
            except BaseException:
                if was_on:                       # cancelled / failed: the programs are still installed
                    try:
                        start_helper()
                    except OSError:
                        pass
                raise
            clean_work(p.paths)                  # a cancelled install may have left its temporary build folder
            complete = (res.get('message') or {}).get('code') == 'complete'
            self.q.put(('progress', 'remove', 0, 1))
            steps, pending = remove_programs(lambda t: self.q.put(('log', t)), keep_setup=not complete)
            res['removed'] = steps
            res['pending_delete'] = pending
            purged = None
            if purge:
                if complete:
                    purged = purge_user_data(lambda t: self.q.put(('log', t)))
                else:
                    self.q.put(('log', '되돌리지 못했거나 확인하지 못한 곳이 있어 설정·기록·백업은 지우지 않았습니다.'))
                    purged = False
            else:
                try:
                    from krpatch import statefile, Paths
                    paths = Paths()
                    d = statefile.load_installed(paths)
                    if d:
                        (d.get('components') or {}).pop('programs', None)
                        (d.get('components') or {}).pop('overlay', None)
                        statefile.save_installed(paths, d)
                except Exception:        # noqa: BLE001
                    pass
            res['purged'] = purged
            self.q.put(('progress', 'remove', 1, 1))
            return res
        self.start('uninstall', work)

    def done_uninstall(self, res):
        self.pending_delete = res.get('pending_delete')
        self.purged = res.get('purged') if self.un_purge.get() else None
        self.result, self.result_op = res, 'uninstall'
        self.log('== 제거 끝 ==')
        self.show_result()

    # ================================================================== auto (test) mode
    def auto_step(self, op, **kw):
        if not self.auto_mode:
            return
        self.auto_results['steps'].append(dict(op=op, **kw))
        if op == 'refresh':
            g = (self.status or {}).get('game')
            self.root.after(300, lambda: self.snap('start'))
            if not g or not g.valid:
                self.root.after(600, lambda: self.auto_finish(True))
                return
            self.root.after(700, self.auto_next)

    def auto_next(self):
        if not self.auto:
            self.auto_finish(False)
            return
        op = self.auto.pop(0)
        if op == 'install':
            self.show_components()
        elif op == 'uninstall':
            self.show_uninstall()
        else:
            self.auto_finish(True)

    def auto_after_result(self):
        self.snap('result_' + (self.result_op or ''))
        if self.patcher:
            self.on_record()
        if self.result_op == 'install' and self.args.auto_test_caption and self.b_testcap.instate(['!disabled']):
            self.on_test_caption()
        if self.result.get('error'):
            self.auto_finish(True)
            return
        self.show('start')
        self.refresh()        # -> auto_step('refresh') -> next op

    def auto_finish(self, failed):
        import json
        self.auto_results['failed'] = failed
        self.auto_results['remaining'] = list(self.auto)
        self.auto_results['log'] = self.lines
        self.auto = []
        self.auto_mode = False     # finished: stop the automatic flow (no re-runs on the start screen)
        if self.args.result_json:
            with open(self.args.result_json, 'w', encoding='utf-8') as f:
                json.dump(self.auto_results, f, ensure_ascii=False, indent=1, default=str)
        if self.args.exit_when_done:
            self.root.after(500, self.on_close)

    # ------------------------------------------------------------------ close
    def on_close(self):
        from tkinter import messagebox
        if self.busy in ('install', 'uninstall'):
            if self.stage in WRITING_STAGES:
                messagebox.showwarning('작업 중', '지금 게임 파일을 바꾸는 중이라 닫을 수 없습니다. [취소]를 누르거나 끝날 때까지 기다려 주세요.\n'
                                                '(전원이 꺼져도 다음에 실행하면 그 구간을 원래대로 돌려놓습니다.)', parent=self.root)
                return
            if messagebox.askyesno('작업 취소', '작업을 취소할까요?', parent=self.root):
                self.cancel.set()
                self.log('취소를 요청했습니다…')
            return
        if self.busy:
            self.cancel.set()
        try:
            if getattr(self, 'purged', None):
                raise OSError('purged')          # the user asked to delete the records: do not write a new one
            from krpatch import Paths
            logs = Paths().logs
            os.makedirs(logs, exist_ok=True)
            with open(os.path.join(logs, 'setup_gui_last.txt'), 'w', encoding='utf-8-sig', newline='\r\n') as f:
                f.write(mask_user('\n'.join(self.lines)) + '\n')
        except OSError:
            pass
        for lnk in TEMP_LNKS:
            try:
                os.remove(lnk)
            except OSError:
                pass
        if self.pending_delete:
            try:
                schedule_delete(self.pending_delete)
            except OSError:
                pass
        self.root.destroy()


def main(argv=None):
    args = parse_args(sys.argv[1:] if argv is None else argv)
    if not getattr(sys, 'frozen', False):
        here = os.path.dirname(os.path.abspath(__file__))
        for p in (here, os.path.join(here, 'wmx'), os.path.join(os.path.dirname(here), 'captions', 'helper')):
            if p not in sys.path:
                sys.path.insert(0, p)
    try:                                  # sharp text on high-DPI screens
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass
    import tkinter as tk
    root = tk.Tk()
    App(root, args)
    root.mainloop()
    return 0


if __name__ == '__main__':
    multiprocessing.freeze_support()
    sys.exit(main())
