"""Madden27.exe process detection (Toolhelp snapshot, same session only)."""
import ctypes
import os
from ctypes import wintypes

GAME = os.environ.get('MADDENKR_GAME_EXE') or 'Madden27.exe'     # env override: tests with a stand-in process only


class _Entry(ctypes.Structure):
    _fields_ = [('size', wintypes.DWORD), ('usage', wintypes.DWORD), ('pid', wintypes.DWORD),
                ('heap', ctypes.c_size_t), ('module', wintypes.DWORD), ('threads', wintypes.DWORD),
                ('parent', wintypes.DWORD), ('priority', wintypes.LONG), ('flags', wintypes.DWORD),
                ('exe', wintypes.WCHAR * 260)]


_k = ctypes.WinDLL('kernel32', use_last_error=True)
_k.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
_k.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
_k.Process32FirstW.argtypes = _k.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_Entry)]
_k.ProcessIdToSessionId.argtypes = [wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
_k.CloseHandle.argtypes = [wintypes.HANDLE]
_k.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
_k.CreateMutexW.restype = wintypes.HANDLE


def game_pids(exe=GAME):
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


def single_instance(name):
    """-> handle if this is the only instance holding `name`, else None."""
    h = _k.CreateMutexW(None, False, name)
    if ctypes.get_last_error() == 183:
        _k.CloseHandle(h)
        return None
    return h
