"""Where the speech pauses inside a clip (CAP8, 2026-12-17): clip_id -> voiced span + pauses, from the ORIGINAL English
audio.  Used by the line-by-line caption reveal (capstyle.schedule_reveal) to put the second caption line at the moment
that part is spoken instead of at a character-proportional guess (the PA announcer drags words, so proportional time
is far off).  Built offline (tools/captions/pause_tools) into tools/captions/pauses.tsv:
    clip_id <TAB> voice0 <TAB> voice1 <TAB> pauses
    pa/primarybank/x/v00    0.06    10.55    0.91:0.26,3.88:0.25,4.86:0.21,8.62:0.33
Times are seconds from the start of the clip audio; pauses = "centre:length" (>= 0.15 s of quiet inside the voiced
span).  Loaded in a background thread; get() returns None until loaded, for clips without a row and when the file is
missing - the caption then uses the character-proportional timing as before.
"""
import logging
import os
import threading

log = logging.getLogger('kocap.display')


def parse_row(v0, v1, ps):
    """-> (voice0, voice1, [(centre, length), ...]) or None."""
    try:
        a, b = float(v0), float(v1)
    except ValueError:
        return None
    if b <= a:
        return None
    out = []
    for part in str(ps or '').split(','):
        try:
            c, l = part.split(':', 1)
            c, l = float(c), float(l)
        except ValueError:
            continue
        if l > 0:
            out.append((c, l))
    return a, b, sorted(out)


class PauseTable:
    def __init__(self, path, background=True):
        self.path = path
        self.rows = {}
        self.ready = threading.Event()
        if background:
            threading.Thread(target=self._load, daemon=True, name='pause-table').start()
        else:
            self._load()

    def _load(self):
        rows = {}
        try:
            with open(self.path, encoding='utf-8-sig') as f:
                head = f.readline().rstrip('\n').split('\t')
                ci, a, b, pi = (head.index(k) for k in ('clip_id', 'voice0', 'voice1', 'pauses'))
                need = max(ci, a, b, pi)
                for line in f:
                    r = line.rstrip('\n').split('\t')
                    if len(r) > need and r[a] and r[b]:
                        rows[r[ci]] = (r[a], r[b], r[pi])
            log.info('pause table loaded: %d clips (%s)', len(rows), self.path)
        except (OSError, ValueError):
            log.info('pause table not loaded (%s): line timing stays character-proportional', self.path)
        self.rows = rows
        self.ready.set()

    def get(self, clip_id):
        r = self.rows.get(clip_id)
        return parse_row(*r) if r else None

    def __len__(self):
        return len(self.rows)


def default_path(index_dir=None):
    from . import paths
    return paths.default_pauses()
