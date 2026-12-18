"""Full clip durations for the caption display (clip_id -> duration_s).

Long commentary lines (two speakers, 20+ s) need the real clip length to keep the caption up while they are spoken.
v0.2 distribution: the table is data\\clip_durations.tsv (columns clip_id, duration_s only - no transcripts), made from
the clip catalog shards (a development tool, not part of this repository).
Loaded in a background thread; get() returns None until loaded or for unknown clips.
"""
import logging
import threading

from . import paths

log = logging.getLogger('kocap.display')


class ClipDurations:
    def __init__(self, path=None, background=True):
        self.path = path or paths.default_durations()
        self.dur = {}
        self.ready = threading.Event()
        if background:
            threading.Thread(target=self._load, daemon=True, name='clip-durations').start()
        else:
            self._load()

    def _load(self):
        d = {}
        try:
            with open(self.path, encoding='utf-8-sig') as f:
                head = f.readline().rstrip('\r\n').split('\t')
                ci, di = head.index('clip_id'), head.index('duration_s')
                for line in f:
                    r = line.rstrip('\r\n').split('\t')
                    if len(r) > max(ci, di):
                        try:
                            d[r[ci]] = float(r[di])
                        except ValueError:
                            pass
            log.info('clip durations loaded: %d (%s)', len(d), self.path)
        except (OSError, ValueError):
            log.exception('clip durations not loaded (%s)', self.path)
        self.dur = d
        self.ready.set()

    def get(self, clip_id):
        return self.dur.get(clip_id)
