"""Steam install detection: registry -> libraryfolders.vdf (every library) -> appmanifest_<appid>.acf."""
import os
import re
import sys

_TOK = re.compile(r'"((?:[^"\\]|\\.)*)"|([{}])')


def parse_vdf(text):
    """minimal KeyValues text parser -> nested dicts (keys lower-cased)."""
    toks = [(m.group(1), m.group(2)) for m in _TOK.finditer(text)]
    pos = 0

    def obj():
        nonlocal pos
        d = {}
        while pos < len(toks):
            s, br = toks[pos]
            if br == '}':
                pos += 1
                return d
            if br == '{':
                raise ValueError('vdf: unexpected {')
            key = s.replace('\\\\', '\\').lower()
            pos += 1
            if pos >= len(toks):
                break
            s2, br2 = toks[pos]
            if br2 == '{':
                pos += 1
                d[key] = obj()
            else:
                d[key] = s2.replace('\\\\', '\\')
                pos += 1
        return d
    return obj()


def read_vdf(path):
    with open(path, encoding='utf-8', errors='replace') as f:
        return parse_vdf(f.read())


def steam_roots():
    out = []
    if sys.platform == 'win32':
        import winreg
        for hive, key, val in ((winreg.HKEY_CURRENT_USER, r'Software\Valve\Steam', 'SteamPath'),
                               (winreg.HKEY_LOCAL_MACHINE, r'SOFTWARE\WOW6432Node\Valve\Steam', 'InstallPath'),
                               (winreg.HKEY_LOCAL_MACHINE, r'SOFTWARE\Valve\Steam', 'InstallPath')):
            try:
                with winreg.OpenKey(hive, key) as k:
                    v = winreg.QueryValueEx(k, val)[0]
                    if v:
                        out.append(os.path.normpath(v))
            except OSError:
                pass
    pf = os.environ.get('ProgramFiles(x86)')
    if pf:
        out.append(os.path.join(pf, 'Steam'))
    seen = []
    for p in out:
        if os.path.isdir(p) and os.path.normcase(p) not in [os.path.normcase(s) for s in seen]:
            seen.append(p)
    return seen


def libraries(root):
    libs = [root]
    vdf = os.path.join(root, 'steamapps', 'libraryfolders.vdf')
    if os.path.exists(vdf):
        try:
            d = read_vdf(vdf).get('libraryfolders', {})
            for k, v in d.items():
                p = v.get('path') if isinstance(v, dict) else (v if k.isdigit() else None)
                if p:
                    libs.append(os.path.normpath(p))
        except Exception:
            pass
    out = []
    for p in libs:
        if os.path.normcase(p) not in [os.path.normcase(x) for x in out]:
            out.append(p)
    return out


class GameInfo:
    def __init__(self, game_dir, acf=None, buildid=None, state_flags=None, source=''):
        self.game_dir = game_dir
        self.acf = acf
        self.buildid = buildid
        self.state_flags = state_flags
        self.source = source

    @property
    def fully_installed(self):
        return self.state_flags is not None and int(self.state_flags) == 4

    def __repr__(self):
        return 'GameInfo(%r, buildid=%r, flags=%r, acf=%r)' % (self.game_dir, self.buildid, self.state_flags, self.acf)


def read_acf(acf):
    d = read_vdf(acf).get('appstate', {})
    return d


def find_game(appid):
    """-> GameInfo or None (first library holding appmanifest_<appid>.acf)"""
    for root in steam_roots():
        for lib in libraries(root):
            acf = os.path.join(lib, 'steamapps', 'appmanifest_%d.acf' % appid)
            if os.path.exists(acf):
                st = read_acf(acf)
                gd = os.path.join(lib, 'steamapps', 'common', st.get('installdir', ''))
                return GameInfo(gd, acf, st.get('buildid'), st.get('stateflags'), 'steam')
    return None


def info_for_dir(game_dir, appid):
    """--game-dir: look for the appmanifest next to it (steamapps/common/<dir> -> steamapps, or the parent folder)."""
    gd = os.path.abspath(game_dir)
    for cand in (os.path.join(os.path.dirname(os.path.dirname(gd)), 'appmanifest_%d.acf' % appid),
                 os.path.join(os.path.dirname(gd), 'appmanifest_%d.acf' % appid)):
        if os.path.exists(cand):
            st = read_acf(cand)
            return GameInfo(gd, cand, st.get('buildid'), st.get('stateflags'), 'game-dir')
    return GameInfo(gd, None, None, None, 'game-dir')
