"""Who speaks when inside a commentary clip (CAP5, 2026-12-17): clip_id -> [(t0, t1, 'C' | 'A'), ...].

C = play-by-play caster (tv: Brandon Gaudin, broadcast: Kate Scott), A = analyst (tv: Charles Davis, broadcast:
Brock Huard).  Times are seconds from the start of the clip audio.  Built offline (speaker analysis, CAP5) into
tools/captions/speaker.tsv:
    clip_id <TAB> segments <TAB> source <TAB> conf
    tv/secondary/bpost_x/v00    0.00-5.60:C;5.60-12.03:A    audio    0.97
Loaded in a background thread (no heavy dependencies); get() returns None until loaded, for clips without a row and
when the file is missing - the caption is then drawn in the normal text colour.
"""
import logging
import os
import threading

log = logging.getLogger('kocap.display')


def parse_segments(s):
    out = []
    for part in str(s or '').split(';'):
        try:
            span, who = part.rsplit(':', 1)
            a, b = span.split('-', 1)
            a, b = float(a), float(b)
        except ValueError:
            continue
        who = who.strip().upper()
        if who in ('C', 'A') and b > a:
            out.append((a, b, who))
    return out or None


class SpeakerTable:
    def __init__(self, path, background=True):
        self.path = path
        self.rows = {}
        self.ready = threading.Event()
        if background:
            threading.Thread(target=self._load, daemon=True, name='speaker-table').start()
        else:
            self._load()

    def _load(self):
        rows = {}
        try:
            with open(self.path, encoding='utf-8-sig') as f:
                head = f.readline().rstrip('\n').split('\t')
                ci, si = head.index('clip_id'), head.index('segments')
                for line in f:
                    r = line.rstrip('\n').split('\t')
                    if len(r) > si and r[si]:
                        rows[r[ci]] = r[si]
            log.info('speaker table loaded: %d clips (%s)', len(rows), self.path)
        except (OSError, ValueError):
            log.info('speaker table not loaded (%s): captions keep the normal colour', self.path)
        self.rows = rows
        self.ready.set()

    def get(self, clip_id):
        s = self.rows.get(clip_id)
        return parse_segments(s) if s else None

    def __len__(self):
        return len(self.rows)


def default_path(index_dir=None):
    from . import paths
    return paths.default_speakers()
