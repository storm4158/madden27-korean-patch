"""Windows start-up registration of the MaddenKR helper (current user only, no admin needed).

Pure standard library (winreg), so the installer (Python 3.14) can import / vendor this file directly:

    import startup
    startup.register_startup(r'<LOCALAPPDATA>\\Programs\\MaddenKR\\helper\\MaddenKR_Helper.exe')
    startup.unregister_startup()
    startup.is_registered()          # -> registered exe path or None

The helper exe offers the same through arguments: --register-startup [--exe PATH], --unregister-startup,
--check-startup (exit code 0 = registered).

Method: HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Run, value MaddenKR_Helper = "<exe>" --background.
"""
import os
import sys

RUN_KEY = r'Software\Microsoft\Windows\CurrentVersion\Run'
VALUE_NAME = 'MaddenKR_Helper'
STARTUP_ARG = '--background'


def _quote(exe):
    return f'"{exe}" {STARTUP_ARG}'


def register_startup(exe_path=None, name=VALUE_NAME):
    """Register `exe_path` (default: this program when frozen) to start with Windows for the current user."""
    import winreg
    exe = exe_path or (sys.executable if getattr(sys, 'frozen', False) else None)
    if not exe:
        raise ValueError('exe_path is required')
    exe = os.path.abspath(exe)
    if not os.path.isfile(exe):
        raise FileNotFoundError(exe)
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
        winreg.SetValueEx(k, name, 0, winreg.REG_SZ, _quote(exe))
    return True


def unregister_startup(name=VALUE_NAME):
    """Remove the registration (True if there was one)."""
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
            winreg.DeleteValue(k, name)
        return True
    except FileNotFoundError:
        return False


def is_registered(name=VALUE_NAME):
    """-> the registered command line, or None."""
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_QUERY_VALUE) as k:
            return winreg.QueryValueEx(k, name)[0]
    except FileNotFoundError:
        return None
