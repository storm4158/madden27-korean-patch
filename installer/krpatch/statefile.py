"""User-data folder and the install state (design 3, 5-3).

%LOCALAPPDATA%\\MaddenKR\\           (state_root; tests pass their own)
    state\\installed.json             summary: installer version, game folder/version, components, relocated targets,
                                     backup index summary, last result
    state\\text_targets.json          every text location we wrote or found applied (uninstall works without text.krp)
    state\\journal.bin                only while a transaction is open (journal.py)
    state\\lock                       one installer at a time
    backup\\                          original bytes of text writes (backup.py)
    state\\games\\<key>\\              the same state files for a SECOND game folder (see paths_for_game)
    logs\\                            one log per run
    work\\                            temporary build folder (deleted after install)"""
import hashlib
import json
import os
import time

from .backup import _atomic_json

STATE_FORMAT = 1


def default_root():
    base = os.environ.get('LOCALAPPDATA') or os.path.join(os.path.expanduser('~'), 'AppData', 'Local')
    return os.path.join(base, 'MaddenKR')


class Paths:
    def __init__(self, root=None, game_key=None):
        self.root = os.path.abspath(root or default_root())
        self.game_key = game_key
        main = os.path.join(self.root, 'state')
        self.state = os.path.join(main, 'games', game_key) if game_key else main
        self.backup = os.path.join(self.root, 'backup')
        self.logs = os.path.join(self.root, 'logs')
        self.work = os.path.join(self.root, 'work')
        self.installed = os.path.join(self.state, 'installed.json')
        self.targets = os.path.join(self.state, 'text_targets.json')
        self.lock = os.path.join(main, 'lock')                 # one installer at a time, whatever the game folder
        # masked caption rows are kept by position, so every game folder has its own file
        self.caption_backup = os.path.join(self.state if game_key else self.backup, 'captions_masked.wmxbak')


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


def _norm(d):
    return os.path.normcase(os.path.normpath(os.path.abspath(d)))


def game_key(game_dir):
    return hashlib.sha256(_norm(game_dir).encode('utf-8')).hexdigest()[:12]


def paths_for_game(root, game_dir):
    """state folder of one game folder. The first (normally only) game uses <root>\\state, as 0.2.0 did; a second folder
    that is installed while the first still exists gets <root>\\state\\games\\<key>. A game that was moved (its old
    folder is gone, the drive is there) keeps its state."""
    from .gamedir import is_game_dir
    main = Paths(root)
    own = Paths(root, game_key(game_dir))
    if os.path.isdir(own.state):
        return own
    d = load_installed(main) or {}
    owner = (d.get('game') or {}).get('game_dir')
    if not owner or _norm(owner) == _norm(game_dir):
        return main
    in_use = os.path.exists(main.targets) or os.path.exists(os.path.join(main.state, 'journal.bin')) or \
        d.get('status') not in (None, 'uninstalled')
    if not in_use:
        return main
    drive = os.path.splitdrive(os.path.abspath(owner))[0]
    gone = not is_game_dir(owner) and (not drive or os.path.exists(drive + os.sep))
    return main if gone else own


def others_need_backup(paths):
    """another game folder still holds our results (its originals are in the shared backup)."""
    main = Paths(paths.root)
    dirs = [main.state]
    games = os.path.join(main.state, 'games')
    if os.path.isdir(games):
        dirs += [os.path.join(games, n) for n in os.listdir(games)]
    return any(_norm(d) != _norm(paths.state) and os.path.exists(os.path.join(d, 'text_targets.json')) for d in dirs)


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
# row = [id, cas_index, off, len, pre, post, bundle, requires, post_anchor|null]     (post_anchor since 0.2.2)
# One location may have several rows (results of different patch versions); the newest is stored last.
class TargetTable:
    def __init__(self, paths):
        self.paths = paths
        self.rows = {}                       # (cas, off, post) -> row
        d = load_json(paths.targets, None) or {}
        try:
            cas = list(d.get('cas') or [])
            for r in d.get('rows') or []:
                c = cas[r[1]]
                self.rows[(c, r[2], r[5])] = dict(id=r[0], cas=c, off=r[2], len=r[3], pre=r[4], post=r[5], bundle=r[6],
                                                  requires=r[7] or [], pa=r[8] if len(r) > 8 else None)
        except (IndexError, TypeError, AttributeError):
            self.rows = {}

    def __len__(self):
        return len(self.rows)

    def add(self, w, cas, off, pa=None):
        k = (cas, off, w['post'])
        old = self.rows.pop(k, None)
        self.rows[k] = dict(id=w['id'], cas=cas, off=off, len=w['len'], pre=w['pre'], post=w['post'],
                            bundle=w.get('bundle'), requires=list(w.get('requires') or []),
                            pa=pa or w.get('pa') or (old or {}).get('pa'))

    def remove(self, key):
        self.rows.pop(key, None)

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
        rows = [[r['id'], ci[r['cas']], r['off'], r['len'], r['pre'], r['post'], r['bundle'], r['requires'], r.get('pa')]
                for r in sorted(self.rows.values(), key=lambda r: (r['cas'], r['off']))]      # stable: newest last
        _atomic_json(self.paths.targets, {'format': 1, 'cas': cas, 'rows': rows})


def purge(paths, logs=False):
    """delete the user data after a complete uninstall (the GUI asks first, design 4-6): state, backup, work
    (and logs when logs=True). The lock file is left if another installer holds it."""
    import shutil
    if others_need_backup(paths):                  # another game folder is still patched: only this game's own files
        for p in (paths.installed, paths.targets, paths.caption_backup):
            try:
                os.remove(p)
            except OSError:
                pass
        if paths.game_key:
            shutil.rmtree(paths.state, ignore_errors=True)
        return
    for d in ([paths.backup, paths.work, os.path.join(paths.root, 'state')] + ([paths.logs] if logs else [])):
        if os.path.isdir(d):
            shutil.rmtree(d, ignore_errors=True)
    try:
        if os.path.isdir(paths.root) and not os.listdir(paths.root):
            os.rmdir(paths.root)
    except OSError:
        pass
