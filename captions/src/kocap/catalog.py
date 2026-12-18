"""Catalog shards (contract) and the Korean caption table.

Shard contract (per bank, written by the development-time catalog tool):
  clips_<bank>.tsv  clip_id, bank, wave, var, duration_s, channels, voiced_channel, sentence_ids, stt_en,
                    stt_avg_logprob, stt_no_speech_prob, feat_row, name_exact   (extra columns are ignored)
  feats_<bank>.npz  feats int8 [frames, 32] = round(features() * 120) over the voiced span (<= 600 frames per clip),
                    offsets int64 [clips + 1]  (row feat_row spans feats[offsets[r]:offsets[r+1]])
  DONE_<bank>       written last; shards without it are skipped (still being produced)
"""
import csv
import glob
import os
import re

import numpy as np

csv.field_size_limit(1 << 24)


def list_banks(shard_dir, require_done=True):
    banks = []
    for p in sorted(glob.glob(os.path.join(shard_dir, 'clips_*.tsv'))):
        bank = os.path.basename(p)[6:-4]
        if not os.path.exists(os.path.join(shard_dir, f'feats_{bank}.npz')):
            continue
        if require_done and not os.path.exists(os.path.join(shard_dir, f'DONE_{bank}')):
            continue
        banks.append(bank)
    # PA first (it is produced first and is the most precise bank)
    return sorted(banks, key=lambda b: (b != 'pa', b))


def read_tsv(path):
    with open(path, encoding='utf-8-sig', newline='') as f:
        rd = csv.reader(f, delimiter='\t', quoting=csv.QUOTE_NONE)
        head = next(rd)
        for r in rd:
            if not r:
                continue
            yield dict(zip(head, r))


def load_shards(shard_dirs, banks=None, min_frames=20, require_done=True, log=print):
    """-> (meta list of dicts, frames int8 [F,32], clip_off int64 [N+1]); clips with < min_frames frames are dropped."""
    if isinstance(shard_dirs, str):
        shard_dirs = [shard_dirs]
    meta, chunks, off = [], [], [0]
    seen = set()
    for d in shard_dirs:
        for bank in list_banks(d, require_done):
            if banks and bank not in banks:
                continue
            z = np.load(os.path.join(d, f'feats_{bank}.npz'))
            feats, offsets = z['feats'], z['offsets']
            kept = dropped = 0
            sel = []
            for row in read_tsv(os.path.join(d, f'clips_{bank}.tsv')):
                cid = row['clip_id']
                if cid in seen:
                    continue
                r = int(row.get('feat_row', '') or -1)
                if r < 0 or r + 1 >= len(offsets):
                    dropped += 1
                    continue
                a, b = int(offsets[r]), int(offsets[r + 1])
                if b - a < min_frames:
                    dropped += 1
                    continue
                seen.add(cid)
                sel.append((a, b))
                meta.append({'clip_id': cid, 'bank': row.get('bank', bank), 'wave': row.get('wave', ''),
                             'var': row.get('var', ''), 'stt_en': row.get('stt_en', ''),
                             'duration_s': row.get('duration_s', '')})
                kept += 1
            if sel:
                idx = np.concatenate([np.arange(a, b) for a, b in sel])
                part = feats[idx]
                chunks.append(part)
                lens = np.array([b - a for a, b in sel], np.int64)
                off.extend((off[-1] + np.cumsum(lens)).tolist())
            log(f'shard {bank}: {kept} clips kept, {dropped} dropped')
    frames = np.concatenate(chunks) if chunks else np.empty((0, 32), np.int8)
    return meta, frames, np.array(off, np.int64)


_NORM = re.compile(r"[^a-z0-9]+")


def text_key(english):
    """Normalised English used to treat different clips with the same words as the same caption."""
    return _NORM.sub(' ', (english or '').lower()).strip()


class KoTable:
    """clip_id -> Korean caption.  Missing entries return None (the caller shows nothing).

    Sources: any number of TSV files with a header containing 'clip_id' and 'ko' (or 'korean'); later files win.
    The table is re-read when a file's modification time changes (so translations can be added while running).
    """

    def __init__(self, paths=()):
        self.paths = [p for p in paths if p]
        self.map = {}
        self.mtimes = {}
        self.reload()

    def reload(self):
        changed = False
        for p in self.paths:
            for f in sorted(glob.glob(p)) if any(ch in p for ch in '*?') else [p]:
                if not os.path.exists(f):
                    continue
                m = os.path.getmtime(f)
                if self.mtimes.get(f) == m:
                    continue
                self.mtimes[f] = m
                changed = True
                for row in read_tsv(f):
                    ko = row.get('ko', row.get('korean', ''))
                    if row.get('clip_id') and ko.strip():
                        self.map[row['clip_id']] = ko.strip()
        return changed

    def get(self, clip_id):
        return self.map.get(clip_id)

    def __len__(self):
        return len(self.map)
