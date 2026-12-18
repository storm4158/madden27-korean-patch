"""Game folder detection for every store (design 4-7).

Order: (1) Steam: registry -> libraryfolders.vdf -> appmanifest_3940610.acf
       (2) EA common registry  HKLM\\SOFTWARE\\WOW6432Node\\EA Sports\\Madden NFL 27  "Install Dir"
       (3) Epic  %ProgramData%\\Epic\\EpicGamesLauncher\\Data\\Manifests\\*.item  (InstallLocation holding Madden27.exe)
           + %ProgramData%\\Epic\\UnrealEngineLauncher\\LauncherInstalled.dat
       (4) the user picks the folder (game_dir argument)
A folder is accepted when it holds Madden27.exe and Data\\Win32\\superbundlelayout.
Game version = __installer\\installerdata.xml <gameVersion version="..."> (store independent); Steam adds buildid/StateFlags."""
import glob
import json
import os
import re
import sys

from . import steam

APPID = 3940610
EXE = 'Madden27.exe'
LAYOUT = ('Data', 'Win32', 'superbundlelayout')
EA_REG_KEY = r'SOFTWARE\WOW6432Node\EA Sports\Madden NFL 27'
EA_REG_VAL = 'Install Dir'
STORE_NAMES = {'steam': 'Steam', 'ea': 'EA app', 'epic': 'Epic Games', 'game-dir': '직접 지정'}

_VER = re.compile(rb'<gameVersion\s+version\s*=\s*"([^"]+)"', re.I)


class GameInfo:
    """game_dir, source ('steam'|'ea'|'epic'|'game-dir'), acf, buildid, state_flags (Steam only),
    game_version (installerdata.xml), store (EAStore.ini StoreName), valid (exe + layout present)."""
    def __init__(self, game_dir, source='game-dir', acf=None, buildid=None, state_flags=None):
        self.game_dir = os.path.normpath(os.path.abspath(game_dir)) if game_dir else game_dir
        self.source = source
        self.acf = acf
        self.buildid = str(buildid) if buildid not in (None, '') else None
        self.state_flags = state_flags
        self.game_version = read_game_version(self.game_dir) if self.game_dir else None
        self.store = read_store_name(self.game_dir) if self.game_dir else None
        self.valid = is_game_dir(self.game_dir) if self.game_dir else False

    @property
    def fully_installed(self):
        """Steam StateFlags == 4. None when not a Steam install (unknown)."""
        if self.state_flags in (None, ''):
            return None
        try:
            return int(self.state_flags) == 4
        except ValueError:
            return None

    def as_dict(self):
        return dict(game_dir=self.game_dir, source=self.source, acf=self.acf, buildid=self.buildid,
                    state_flags=self.state_flags, game_version=self.game_version, store=self.store, valid=self.valid)

    def __repr__(self):
        return 'GameInfo(%r, source=%s, version=%s, buildid=%s, flags=%s, valid=%s)' % (
            self.game_dir, self.source, self.game_version, self.buildid, self.state_flags, self.valid)


def is_game_dir(d):
    try:
        return bool(d) and os.path.isfile(os.path.join(d, EXE)) and os.path.isdir(os.path.join(d, *LAYOUT))
    except OSError:
        return False


def _find_ci(d, *parts):
    """case-insensitive path join (the folder is '__Installer' on Steam); -> path or None"""
    cur = d
    for p in parts:
        cand = os.path.join(cur, p)
        if os.path.exists(cand):
            cur = cand
            continue
        try:
            names = os.listdir(cur)
        except OSError:
            return None
        hit = [n for n in names if n.lower() == p.lower()]
        if not hit:
            return None
        cur = os.path.join(cur, hit[0])
    return cur


def read_game_version(game_dir):
    """'1.0.141.59947' or None"""
    p = _find_ci(game_dir, '__installer', 'installerdata.xml') if game_dir else None
    if not p:
        return None
    try:
        with open(p, 'rb') as f:
            m = _VER.search(f.read(1 << 20))
        return m.group(1).decode('ascii', 'replace') if m else None
    except OSError:
        return None


def read_store_name(game_dir):
    p = _find_ci(game_dir, 'EAStore.ini') if game_dir else None
    if not p:
        return None
    try:
        with open(p, encoding='utf-8', errors='replace') as f:
            for line in f:
                k, _, v = line.partition('=')
                if k.strip().lower() == 'storename':
                    return v.strip() or None
    except OSError:
        pass
    return None


# ---------------------------------------------------------------- sources
def steam_candidates(appid=APPID):
    out = []
    try:
        roots = steam.steam_roots()
    except Exception:
        roots = []
    for root in roots:
        for lib in steam.libraries(root):
            acf = os.path.join(lib, 'steamapps', 'appmanifest_%d.acf' % appid)
            if os.path.exists(acf):
                try:
                    st = steam.read_acf(acf)
                except Exception:
                    continue
                gd = os.path.join(lib, 'steamapps', 'common', st.get('installdir', '') or 'Madden NFL 27')
                out.append(GameInfo(gd, 'steam', acf, st.get('buildid'), st.get('stateflags')))
    return out


def _reg_value(hive, key, val):
    if sys.platform != 'win32':
        return None
    import winreg
    for view in (0, getattr(winreg, 'KEY_WOW64_64KEY', 0), getattr(winreg, 'KEY_WOW64_32KEY', 0)):
        try:
            with winreg.OpenKey(hive, key, 0, winreg.KEY_READ | view) as k:
                v = winreg.QueryValueEx(k, val)[0]
                if v:
                    return str(v)
        except OSError:
            continue
    return None


def ea_candidates():
    if sys.platform != 'win32':
        return []
    import winreg
    out = []
    for key in (EA_REG_KEY, r'SOFTWARE\EA Sports\Madden NFL 27'):
        v = _reg_value(winreg.HKEY_LOCAL_MACHINE, key, EA_REG_VAL)
        if v:
            out.append(GameInfo(v.strip().strip('"'), 'ea'))
    return out


def epic_candidates(program_data=None):
    pd = program_data or os.environ.get('ProgramData') or r'C:\ProgramData'
    out = []
    for item in sorted(glob.glob(os.path.join(pd, 'Epic', 'EpicGamesLauncher', 'Data', 'Manifests', '*.item'))):
        try:
            with open(item, encoding='utf-8', errors='replace') as f:
                d = json.load(f)
        except (OSError, ValueError):
            continue
        loc = d.get('InstallLocation') if isinstance(d, dict) else None
        if loc and os.path.isfile(os.path.join(loc, EXE)):
            out.append(GameInfo(loc, 'epic'))
    dat = os.path.join(pd, 'Epic', 'UnrealEngineLauncher', 'LauncherInstalled.dat')
    try:
        with open(dat, encoding='utf-8', errors='replace') as f:
            d = json.load(f)
        for e in d.get('InstallationList') or []:
            loc = e.get('InstallLocation')
            if loc and os.path.isfile(os.path.join(loc, EXE)):
                out.append(GameInfo(loc, 'epic'))
    except (OSError, ValueError, AttributeError):
        pass
    return out


def find_games(appid=APPID):
    """every detected install (valid folders first, de-duplicated): [GameInfo]. Never raises."""
    seen = set()
    out = []
    for fn in (lambda: steam_candidates(appid), ea_candidates, epic_candidates):
        try:
            cands = fn()
        except Exception:
            cands = []
        for g in cands:
            key = os.path.normcase(g.game_dir or '')
            if not g.game_dir or key in seen:
                continue
            seen.add(key)
            out.append(g)
    out.sort(key=lambda g: not g.valid)
    return out


def locate(game_dir=None, appid=APPID):
    """-> GameInfo (may be invalid when game_dir is given: check .valid). None when nothing was found automatically."""
    if game_dir:
        return info_for_dir(game_dir, appid)
    for g in find_games(appid):
        if g.valid:
            return g
    return None


def info_for_dir(game_dir, appid=APPID):
    """user-picked folder: Steam appmanifest next to it is read when present (steamapps/common/<dir> -> steamapps)."""
    gd = os.path.abspath(game_dir)
    for cand in (os.path.join(os.path.dirname(os.path.dirname(gd)), 'appmanifest_%d.acf' % appid),
                 os.path.join(os.path.dirname(gd), 'appmanifest_%d.acf' % appid)):
        if os.path.exists(cand):
            try:
                st = steam.read_acf(cand)
                if os.path.normcase(st.get('installdir', '')) == os.path.normcase(os.path.basename(gd)) or not st.get('installdir'):
                    return GameInfo(gd, 'steam', cand, st.get('buildid'), st.get('stateflags'))
            except Exception:
                pass
    return GameInfo(gd, 'game-dir')
