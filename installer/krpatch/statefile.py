"""User-data folder and the install state (design 3, 5-3).

%LOCALAPPDATA%\\MaddenKR\\           (state_root; tests pass their own)
    state\\installed.json             summary: installer version, game folder/version, components, relocated targets,
                                     backup index summary, last result
    state\\text_targets.json          every text location we wrote or found applied (uninstall works without text.krp)
    state\\journal.bin                only while a transaction is open (journal.py)
    state\\lock                       one installer at a time
    backup\\                          original bytes of text writes (backup.py)
    logs\\                            one log per run
    work\\                            temporary build folder (deleted after install)"""
import json
import os
import time

from .backup import _atomic_json

STATE_FORMAT = 1


def default_root():
    base = os.environ.get('LOCALAPPDATA') or os.path.join(os.path.expanduser('~'), 'AppData', 'Local')
    return os.path.join(base, 'MaddenKR')


class Paths:
    def __init__(self, root=None):
        self.root = os.path.abspath(root or default_root())
        self.state = os.path.join(self.root, 'state')
        self.backup = os.path.join(self.root, 'backup')
        self.logs = os.path.join(self.root, 'logs')
        self.work = os.path.join(self.root, 'work')
        self.installed = os.path.join(self.state, 'installed.json')
        self.targets = os.path.join(self.state, 'text_targets.json')
        self.lock = os.path.join(self.state, 'lock')


def load_json(path, default=None):
    try:
        with open(path, encoding='utf-8') as f:
            return json.load(f)
    except FileNotFoundError:
        return default
    except (OSError, ValueError):
        return default


def load_installed(paths):
    return load_json(paths.installed, None)


def save_installed(paths, d):
    os.makedirs(paths.state, exist_ok=True)
    d = dict(d)
    d['format'] = STATE_FORMAT
    d['updated'] = time.strftime('%Y-%m-%d %H:%M:%S')
    _atomic_json(paths.installed, d, indent=1)
    return d


def update_component(paths, name, info):
    """for the GUI (W6): record a component that the core does not install itself, e.g.
    update_component(paths, 'overlay', {'installed': True, 'dir': ...}) or ('overlay', None) after removal."""
    d = load_installed(paths) or {}
    comps = d.setdefault('components', {})
    if info is None:
        comps.pop(name, None)
    else:
        comps[name] = info
    return save_installed(paths, d)


# ------------------------------------------------------------ text target table
# row = [id, cas_index, off, len, pre, post, bundle, requires]
class TargetTable:
    def __init__(self, paths):
        self.paths = paths
        d = load_json(paths.targets, None) or {}
        self.cas = list(d.get('cas') or [])
        self.rows = {}
        for r in d.get('rows') or []:
            cas = self.cas[r[1]]
            self.rows[(cas, r[2])] = dict(id=r[0], cas=cas, off=r[2], len=r[3], pre=r[4], post=r[5], bundle=r[6],
                                          requires=r[7] or [])

    def __len__(self):
        return len(self.rows)

    def add(self, w, cas, off):
        self.rows[(cas, off)] = dict(id=w['id'], cas=cas, off=off, len=w['len'], pre=w['pre'], post=w['post'],
                                     bundle=w.get('bundle'), requires=list(w.get('requires') or []))

    def remove(self, cas, off):
        self.rows.pop((cas, off), None)

    def hints(self):
        """{id: [(cas, off)]} for TextScanner"""
        out = {}
        for (cas, off), r in self.rows.items():
            out.setdefault(r['id'], []).append((cas, off))
        return out

    def save(self):
        os.makedirs(self.paths.state, exist_ok=True)
        if not self.rows:
            try:
                os.remove(self.paths.targets)
            except FileNotFoundError:
                pass
            return
        cas = sorted({k[0] for k in self.rows})
        ci = {c: i for i, c in enumerate(cas)}
        rows = [[r['id'], ci[r['cas']], r['off'], r['len'], r['pre'], r['post'], r['bundle'], r['requires']]
                for _, r in sorted(self.rows.items())]
        _atomic_json(self.paths.targets, {'format': 1, 'cas': cas, 'rows': rows})


def purge(paths, logs=False):
    """delete the user data after a complete uninstall (the GUI asks first, design 4-6): state, backup, work
    (and logs when logs=True). The lock file is left if another installer holds it."""
    import shutil
    for d in ([paths.backup, paths.work, paths.state] + ([paths.logs] if logs else [])):
        if os.path.isdir(d):
            shutil.rmtree(d, ignore_errors=True)
    try:
        if os.path.isdir(paths.root) and not os.listdir(paths.root):
            os.rmdir(paths.root)
    except OSError:
        pass
