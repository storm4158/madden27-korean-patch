"""Anchor-embedding IVF index over the clip catalog, plus clip relations.

Retrieval unit: an "anchor" = 24 frames (0.24 s) of a clip, mean-pooled in 8 blocks of 3 frames (256 dims), projected
with PCA to D dims, L2-normalised, stored as int8.  Catalog anchors start every `stride` frames within the first
`span` frames of each clip; the stream is queried every 2 frames, so a query is always within 1 frame of an anchor.
An inverted file (spherical k-means, `nlist` lists) keeps a query to ~nprobe/nlist of the anchors.

Relations (computed offline by querying each clip's opening against the index):
  dup     group id of clips whose audio is (near) identical end to end -> interchangeable captions
  uniq    frame from which the clip is distinguishable from every catalog clip that shares its opening
  prefix  1 if the whole clip is the opening of a longer clip (must hear past its end before committing)

Files in the index folder: meta.json, clips.tsv, frames.npy, clip_off.npy, pca.npz, ivf.npz, anchors_*.npy, rel.npz
"""
import json
import os
import time

import numpy as np

from .features import BANDS, QSCALE

VERSION = 1
DEFAULTS = dict(block=3, nblocks=8, stride=16, span=400, dim=48, nlist=0, kmeans_iter=10, train=250000)


def pooled_windows(x, positions, block, nblocks):
    """x float32 [T,32]; positions int [Q] (window start) -> [Q, nblocks*32] block means."""
    cs = np.zeros((len(x) + 1, x.shape[1]), np.float64)
    np.cumsum(x, axis=0, out=cs[1:])
    k = np.arange(nblocks) * block
    starts = positions[:, None] + k[None, :]                  # [Q, nb]
    pooled = (cs[starts + block] - cs[starts]) / block       # [Q, nb, 32]
    return pooled.reshape(len(positions), -1).astype(np.float32)


class Projector:
    def __init__(self, mu, comps, block, nblocks):
        self.mu, self.comps, self.block, self.nblocks = mu.astype(np.float32), comps.astype(np.float32), block, nblocks
        self.width = block * nblocks

    def embed(self, x, positions):
        if len(positions) == 0:
            return np.empty((0, self.comps.shape[1]), np.float32)
        v = (pooled_windows(x, positions, self.block, self.nblocks) - self.mu) @ self.comps
        return v / np.maximum(np.linalg.norm(v, axis=1, keepdims=True), 1e-6)


def _clip_anchor_positions(n, width, stride, span):
    last = min(n, span) - width
    if last < 0:
        return np.zeros(0, np.int64)
    return np.arange(0, last + 1, stride, dtype=np.int64)


def _kmeans(x, k, iters, rng, log):
    cent = x[rng.choice(len(x), k, replace=False)].copy()
    for it in range(iters):
        assign = np.empty(len(x), np.int64)
        for s in range(0, len(x), 65536):
            assign[s:s + 65536] = np.argmax(x[s:s + 65536] @ cent.T, axis=1)
        new = np.zeros_like(cent)
        np.add.at(new, assign, x)
        counts = np.bincount(assign, minlength=k)
        empty = counts == 0
        new[empty] = x[rng.choice(len(x), int(empty.sum()), replace=False)]
        cent = new / np.maximum(np.linalg.norm(new, axis=1, keepdims=True), 1e-6)
        log(f'  kmeans iter {it + 1}/{iters}, empty={int(empty.sum())}')
    return cent.astype(np.float32)


def build(meta, frames, clip_off, out_dir, log=print, **params):
    p = dict(DEFAULTS)
    p.update({k: v for k, v in params.items() if v is not None})
    os.makedirs(out_dir, exist_ok=True)
    t0 = time.time()
    rng = np.random.default_rng(7)
    n = len(meta)
    lens = np.diff(clip_off)
    width = p['block'] * p['nblocks']
    # anchors
    a_clip, a_pos = [], []
    for c in range(n):
        pos = _clip_anchor_positions(int(lens[c]), width, p['stride'], p['span'])
        a_clip.append(np.full(len(pos), c, np.int32))
        a_pos.append(pos.astype(np.int16))
    a_clip = np.concatenate(a_clip)
    a_pos = np.concatenate(a_pos)
    A = len(a_clip)
    log(f'{n} clips, {len(frames)} frames, {A} anchors')
    # PCA on a sample of pooled anchors
    samp = np.sort(rng.choice(A, min(A, p['train']), replace=False))
    pooled = _pooled_for(frames, clip_off, a_clip[samp], a_pos[samp], p)
    mu = pooled.mean(axis=0)
    cov = np.cov((pooled - mu).T)
    w, v = np.linalg.eigh(cov)
    comps = v[:, ::-1][:, :p['dim']].astype(np.float32)
    log(f'PCA: {p["dim"]} dims keep {w[::-1][:p["dim"]].sum() / w.sum():.3f} of variance')
    proj = Projector(mu, comps, p['block'], p['nblocks'])
    # embed all anchors
    vecs = np.empty((A, p['dim']), np.int8)
    for s in range(0, A, 200000):
        e = _pooled_for(frames, clip_off, a_clip[s:s + 200000], a_pos[s:s + 200000], p)
        e = (e - mu) @ comps
        e /= np.maximum(np.linalg.norm(e, axis=1, keepdims=True), 1e-6)
        vecs[s:s + len(e)] = np.clip(np.round(e * 127), -127, 127).astype(np.int8)
    log(f'embedded anchors ({time.time() - t0:.0f}s)')
    nlist = p['nlist'] or int(np.clip(2 ** round(np.log2(np.sqrt(A) * 2)), 16, 8192))
    p['nlist'] = nlist
    tr = vecs[rng.choice(A, min(A, p['train']), replace=False)].astype(np.float32) / 127
    cent = _kmeans(tr, nlist, p['kmeans_iter'], rng, log)
    assign = np.empty(A, np.int32)
    for s in range(0, A, 131072):
        assign[s:s + 131072] = np.argmax(vecs[s:s + 131072].astype(np.float32) @ cent.T, axis=1)
    order = np.argsort(assign, kind='stable')
    list_off = np.zeros(nlist + 1, np.int64)
    list_off[1:] = np.cumsum(np.bincount(assign, minlength=nlist))
    log(f'IVF: {nlist} lists, max list {int(np.diff(list_off).max())} ({time.time() - t0:.0f}s)')
    np.save(os.path.join(out_dir, 'frames.npy'), frames)
    np.save(os.path.join(out_dir, 'clip_off.npy'), clip_off)
    np.save(os.path.join(out_dir, 'cat_mean.npy'), catalog_mean(frames))
    np.savez(os.path.join(out_dir, 'pca.npz'), mu=mu, comps=comps)
    np.savez(os.path.join(out_dir, 'ivf.npz'), centroids=cent, list_off=list_off)
    np.save(os.path.join(out_dir, 'anchors_vec.npy'), vecs[order])
    np.save(os.path.join(out_dir, 'anchors_clip.npy'), a_clip[order])
    np.save(os.path.join(out_dir, 'anchors_pos.npy'), a_pos[order])
    with open(os.path.join(out_dir, 'clips.tsv'), 'w', encoding='utf-8') as w:
        w.write('clip_id\tbank\twave\tvar\tstt_en\tnframes\n')
        for c, m in enumerate(meta):
            en = (m.get('stt_en') or '').replace('\t', ' ').replace('\n', ' ')
            w.write(f"{m['clip_id']}\t{m['bank']}\t{m['wave']}\t{m['var']}\t{en}\t{int(lens[c])}\n")
    p.update(version=VERSION, clips=n, frames=int(len(frames)), anchors=int(A), built=time.strftime('%Y-%m-%d %H:%M'))
    with open(os.path.join(out_dir, 'meta.json'), 'w', encoding='utf-8') as w:
        json.dump(p, w, indent=1)
    log(f'index written to {out_dir} ({time.time() - t0:.0f}s)')
    return p


def catalog_mean(frames, sample=2_000_000):
    """Mean contract vector over (a strided sample of) all catalog frames -> float32 [32]."""
    step = max(1, len(frames) // sample)
    return (np.asarray(frames[::step], np.float32).mean(axis=0) / QSCALE).astype(np.float32)


def _pooled_for(frames, clip_off, clips, pos, p):
    """Pooled vectors for (clip, pos) anchors straight from the int8 frame store."""
    width = p['block'] * p['nblocks']
    base = clip_off[clips] + pos.astype(np.int64)
    idx = base[:, None] + np.arange(width)[None, :]
    win = frames[idx].astype(np.float32) / QSCALE                   # [Q, width, 32]
    return win.reshape(len(clips), p['nblocks'], p['block'], BANDS).mean(axis=2).reshape(len(clips), -1)


class Index:
    def __init__(self, path, mmap=True):
        self.path = path
        with open(os.path.join(path, 'meta.json'), encoding='utf-8') as f:
            self.p = json.load(f)
        mm = 'r' if mmap else None
        self.frames = np.load(os.path.join(path, 'frames.npy'), mmap_mode=mm)
        self.clip_off = np.load(os.path.join(path, 'clip_off.npy'))
        self.lens = np.diff(self.clip_off).astype(np.int64)
        z = np.load(os.path.join(path, 'pca.npz'))
        self.proj = Projector(z['mu'], z['comps'], self.p['block'], self.p['nblocks'])
        z = np.load(os.path.join(path, 'ivf.npz'))
        self.cent, self.list_off = z['centroids'], z['list_off']
        self.vecs = np.load(os.path.join(path, 'anchors_vec.npy'))
        self.a_clip = np.load(os.path.join(path, 'anchors_clip.npy'))
        self.a_pos = np.load(os.path.join(path, 'anchors_pos.npy')).astype(np.int64)
        self.clip_ids, self.banks, self.waves, self.stt = [], [], [], []
        with open(os.path.join(path, 'clips.tsv'), encoding='utf-8') as f:
            next(f)
            for line in f:
                r = line.rstrip('\n').split('\t')
                self.clip_ids.append(r[0]); self.banks.append(r[1]); self.waves.append(r[2]); self.stt.append(r[4])
        self.n = len(self.clip_ids)
        self.id_of = {c: i for i, c in enumerate(self.clip_ids)}
        rel = os.path.join(path, 'rel.npz')
        if os.path.exists(rel):
            z = np.load(rel)
            self.dup, self.uniq, self.prefix = z['dup'], z['uniq'].astype(np.int64), z['prefix']
        else:
            self.dup = np.arange(self.n, dtype=np.int32)
            self.uniq = np.zeros(self.n, np.int64)
            self.prefix = np.zeros(self.n, np.int8)
        self.width = self.proj.width
        cm = os.path.join(path, 'cat_mean.npy')     # mean contract vector of the catalog (stream equalisation target)
        self.cat_mean = np.load(cm).astype(np.float64) if os.path.exists(cm) else None

    def ref(self, clip):
        a, b = self.clip_off[clip], self.clip_off[clip + 1]
        return np.asarray(self.frames[a:b], dtype=np.float32) / QSCALE

    def search(self, q, nprobe=16, topk=32, min_sim=0.0):
        """q float32 [Q, D] unit vectors -> list (per query) of (sims, clips, anchor positions) arrays."""
        out = []
        if len(q) == 0:
            return out
        cs = q @ self.cent.T
        npr = min(nprobe, len(self.cent))
        lists = np.argpartition(-cs, npr - 1, axis=1)[:, :npr]
        lo, hi = self.list_off[lists], self.list_off[lists + 1]
        for i in range(len(q)):
            idx = np.concatenate([np.arange(a, b) for a, b in zip(lo[i], hi[i])])
            if len(idx) == 0:
                out.append((np.empty(0, np.float32), np.empty(0, np.int64), np.empty(0, np.int64)))
                continue
            s = (self.vecs[idx].astype(np.float32) @ q[i]) / 127.0
            k = min(topk, len(s))
            top = np.argpartition(-s, k - 1)[:k]
            top = top[s[top] >= min_sim]
            sel = idx[top]
            out.append((s[top], self.a_clip[sel].astype(np.int64), self.a_pos[sel]))
        return out
