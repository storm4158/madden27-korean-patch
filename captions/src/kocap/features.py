"""Shared feature contract and a streaming extractor.

Contract (identical to the catalog shards): 16 kHz mono, frames of 512 samples every 160 samples (10 ms), Hann
window, power spectrum bins 4..131 summed in 32 groups of 4 (125 Hz .. 4125 Hz), log with a per-frame relative
floor, mean-centred and L2-normalised.  Catalog rows store round(features * 120) as int8 over the voiced span.
"""
import numpy as np

RATE = 16000
FRAME = 512
HOP = 160
BANDS = 32
QSCALE = 120.0
WINDOW = np.hanning(FRAME)


def band_power(samples):
    """Power in the 32 contract bands for every complete frame -> float64 [frames, 32]."""
    samples = np.asarray(samples, dtype=np.float64)
    if len(samples) < FRAME:
        return np.empty((0, BANDS))
    frames = np.lib.stride_tricks.sliding_window_view(samples, FRAME)[::HOP]
    power = np.abs(np.fft.rfft(frames * WINDOW, axis=1)) ** 2
    return power[:, 4:132].reshape(len(frames), BANDS, 4).sum(axis=2)


def normalize_bands(bands):
    """Band power -> contract feature vectors (float32 [frames, 32], unit norm)."""
    if len(bands) == 0:
        return np.empty((0, BANDS), dtype=np.float32)
    log_bands = np.log(bands + bands.max(axis=1, keepdims=True) * 1e-4 + 1e-10)
    centered = log_bands - log_bands.mean(axis=1, keepdims=True)
    return (centered / np.maximum(np.linalg.norm(centered, axis=1, keepdims=True), 1e-6)).astype(np.float32)


def features(samples):
    """The contract feature function (same definition as the catalog builder)."""
    return normalize_bands(band_power(samples))


def voiced_span(samples):
    """(start, end) sample indices of the voiced span, contract rule: 10 ms RMS >= max(0.003, 9 % of peak)."""
    samples = np.asarray(samples, dtype=np.float32)
    if len(samples) < FRAME:
        return None
    blocks = np.lib.stride_tricks.sliding_window_view(samples, HOP)[::HOP]
    level = np.sqrt(np.mean(blocks.astype(np.float64) ** 2, axis=1))
    voiced = np.flatnonzero(level >= max(0.003, level.max() * 0.09))
    if not voiced.size:
        return None
    return int(voiced[0]) * HOP, (int(voiced[-1]) + 1) * HOP


def quantize(feats):
    return np.clip(np.round(feats * QSCALE), -127, 127).astype(np.int8)


def resample_to_16k(samples, rate):
    """Resample mono float32/int16 audio to 16 kHz with libswresample (same path as the runtime)."""
    import av
    samples = np.asarray(samples)
    if samples.dtype == np.int16:
        samples = samples.astype(np.float32) / 32768.0
    samples = np.ascontiguousarray(samples, dtype=np.float32).reshape(1, -1)
    if rate == RATE:
        return samples.ravel().copy()
    rs = av.AudioResampler(format='fltp', layout='mono', rate=RATE)
    fr = av.AudioFrame.from_ndarray(samples, format='fltp', layout='mono')
    fr.sample_rate = int(rate)
    parts = [c.to_ndarray().ravel() for c in rs.resample(fr)]
    parts += [c.to_ndarray().ravel() for c in rs.resample(None)]
    return np.concatenate(parts).astype(np.float32) if parts else np.empty(0, np.float32)


class StreamResampler:
    """Incremental resampler (device rate, any channel count) -> 16 kHz mono float32."""

    def __init__(self, rate):
        import av
        self.rate = int(rate)
        self._av = av
        self.rs = None if self.rate == RATE else av.AudioResampler(format='fltp', layout='mono', rate=RATE)

    def push(self, pcm):
        pcm = np.asarray(pcm, dtype=np.float32)
        mono = pcm.mean(axis=1) if pcm.ndim == 2 else pcm
        if self.rs is None:
            return mono.copy()
        fr = self._av.AudioFrame.from_ndarray(np.ascontiguousarray(mono[None, :]), format='fltp', layout='mono')
        fr.sample_rate = self.rate
        out = [c.to_ndarray().ravel() for c in self.rs.resample(fr)]
        return np.concatenate(out).astype(np.float32) if out else np.empty(0, np.float32)


class NoiseFloor:
    """Per-band noise floor tracker for query-side spectral subtraction (minimum statistics over ~1.6 s).

    The catalog is clean studio speech; the game adds crowd beds, rain, music.  Subtracting a slowly varying floor
    before the log makes the query features closer to the clean catalog features.  This touches only the query side,
    the catalog contract is unchanged.
    """

    def __init__(self, history=160, sub=16, alpha=1.0, beta=0.08):
        self.sub = sub                     # frames per sub-window
        self.nsub = max(2, history // sub)
        self.alpha, self.beta = alpha, beta
        self.mins = []                     # minima of completed sub-windows
        self.cur = None
        self.count = 0
        self.floor = None

    def process(self, bands):
        """bands: [n, 32] power -> denoised power (same shape)."""
        out = np.empty_like(bands)
        for i, b in enumerate(bands):
            self.cur = b.copy() if self.cur is None else np.minimum(self.cur, b)
            self.count += 1
            if self.count >= self.sub:
                self.mins.append(self.cur)
                self.mins = self.mins[-self.nsub:]
                self.cur, self.count = None, 0
                # minimum statistics are biased low; 1.5x is a common compensation for ~16-frame sub-windows
                self.floor = np.min(self.mins, axis=0) * 1.5
            if self.floor is None:
                out[i] = b
            else:
                out[i] = np.maximum(b - self.alpha * self.floor, self.beta * b)
        return out


def denoised_features(samples, **kw):
    """Batch version of the query-side denoised features (for evaluation)."""
    nf = NoiseFloor(**kw)
    return normalize_bands(nf.process(band_power(samples)))


class SpeechMask:
    """Marks time-frequency cells where the stream is clearly above the background (speech-dominated).

    Noise floor per band = minimum over ~1.6 s of the 10-frame smoothed band power (x1.5 bias compensation).
    cell reliable  <=>  power > gamma * floor.  Frames with few reliable bands get little weight.
    """

    def __init__(self, gamma=3.0, history=160, sub=16, smooth=10):
        self.gamma, self.sub, self.nsub, self.smooth = gamma, sub, max(2, history // sub), smooth
        self.recent = []
        self.mins = []
        self.cur = None
        self.count = 0
        self.floor = None

    def process(self, bands):
        mask = np.ones(bands.shape, bool)
        for i, b in enumerate(bands):
            self.recent.append(b)
            if len(self.recent) > self.smooth:
                self.recent.pop(0)
            sm = np.mean(self.recent, axis=0)
            self.cur = sm if self.cur is None else np.minimum(self.cur, sm)
            self.count += 1
            if self.count >= self.sub:
                self.mins.append(self.cur)
                self.mins = self.mins[-self.nsub:]
                self.cur, self.count = None, 0
                self.floor = np.min(self.mins, axis=0) * 1.5
            if self.floor is not None:
                mask[i] = b > self.gamma * self.floor
        return mask


def masked_stream_vectors(bands, mask):
    """Stream side of the masked cosine: log bands centred over the reliable bands, zero elsewhere, unit norm.
    -> (sm float32 [n,32], m float32 [n,32], cnt float32 [n])"""
    logp = np.log(bands + bands.max(axis=1, keepdims=True) * 1e-4 + 1e-10)
    m = mask.astype(np.float32)
    cnt = m.sum(axis=1)
    mean = (logp * m).sum(axis=1, keepdims=True) / np.maximum(cnt[:, None], 1)
    sm = (logp - mean) * m
    sm /= np.maximum(np.linalg.norm(sm, axis=1, keepdims=True), 1e-6)
    return sm.astype(np.float32), m, cnt.astype(np.float32)


def masked_cos(ref, sm, m, cnt):
    """Cosine between clean reference frames and stream frames over the stream's reliable bands only.
    ref [n,32] (contract vectors); sm, m [n,32]; cnt [n]  ->  [n]"""
    num = np.einsum('ij,ij->i', ref, sm)
    s1 = np.einsum('ij,ij->i', ref, m)
    s2 = np.einsum('ij,ij->i', ref * ref, m)
    var = s2 - s1 * s1 / np.maximum(cnt, 1)
    return num / np.sqrt(np.maximum(var, 1e-6))


def frame_weight(cnt, lo=4.0, span=12.0):
    return np.clip((cnt - lo) / span, 0.0, 1.0).astype(np.float32)


class BlockNoiseFloor:
    """Per-band background floor = 1.5 x minimum of the 10-frame smoothed band power over the last ~1.6 s.
    Updated once per pushed block (vectorised)."""

    def __init__(self, history=160, smooth=10):
        self.history, self.smooth = history, smooth
        self.tail = np.empty((0, BANDS))
        self.sm = np.empty((0, BANDS))

    def process(self, bands):
        ext = np.vstack((self.tail, bands))
        cs = np.vstack((np.zeros((1, BANDS)), np.cumsum(ext, axis=0)))
        k = np.arange(len(self.tail), len(ext))
        lo = np.maximum(0, k + 1 - self.smooth)
        sm = (cs[k + 1] - cs[lo]) / (k + 1 - lo)[:, None]
        self.tail = ext[-(self.smooth - 1):]
        self.sm = np.vstack((self.sm, sm))[-self.history:]
        return self.sm.min(axis=0) * 1.5


# Residual spectral transfer of the game's commentary path after the long-term equalisation (2026-12-16): mean over
# 204 aligned true lines of a real 33-min game of (stream masked vector - catalog vector on the same bands), in the
# unit-vector domain.  Same shape on a separate session (corr 0.74): more 125-250 Hz and 750-1250 Hz, less above
# 2.3 kHz.  StreamFeaturizer(xfer=g) divides the band power by exp(g * 10 * GAME_TRANSFER).
GAME_TRANSFER = np.array([0.117, 0.063, 0.032, 0.018, 0.004, 0.030, 0.055, 0.066, 0.076, 0.041, 0.042, 0.019, 0.010,
                          0.014, 0.009, 0.038, 0.029, -0.002, -0.017, -0.024, -0.039, -0.052, -0.049, -0.051, -0.055,
                          -0.057, -0.054, -0.042, -0.043, -0.038, -0.038, -0.038])


class StreamFeaturizer:
    """Turns arbitrary-length 16 kHz chunks into frames; frame k covers samples [k*HOP, k*HOP+FRAME).

    push() -> dict(first=abs index, feats=denoised contract vectors (retrieval), sm/m/cnt (masked matching),
                   w=frame weight, rms)
    """

    def __init__(self, denoise=True, gamma=3.0, alpha=1.0, beta=0.08, eq=0.0, eq_ref=None, eq_tau=30.0, eq_warm=3.0,
                 eq_norm=10.0, eq_rms=0.0015, match_denoise=False, xfer=0.0):
        self.buf = np.empty(0, np.float32)
        self.frames_done = 0
        self.base = 0
        self.denoise, self.gamma, self.alpha, self.beta = denoise, gamma, alpha, beta
        self.floor = BlockNoiseFloor()
        # long-term spectral equalisation (real game audio, 2026-12-16): the game's mix (crowd bed, broadcast EQ) gives
        # the stream a steady spectral tilt against the clean catalog (500-1400 Hz several dB stronger, > 3 kHz several
        # dB weaker, relative to the frame mean).  The running mean of the stream's contract vectors over active frames is pulled towards
        # the catalog mean (eq_ref) by a per-band gain applied to the band power before everything else.
        # eq = strength (0 = off), eq_tau = averaging time (s), eq_warm = s of active audio before full strength.
        self.eq, self.eq_ref, self.eq_tau, self.eq_warm, self.eq_norm, self.eq_rms = (
            eq, eq_ref, eq_tau, eq_warm, eq_norm, eq_rms)
        self.eq_mean, self.eq_cnt = None, 0
        self.match_denoise = match_denoise
        self.xfer_gain = np.exp(-xfer * 10.0 * GAME_TRANSFER)[None, :] if xfer else None

    def _equalise(self, bands, rms):
        act = rms > self.eq_rms
        k = int(act.sum())
        if k:
            bm = normalize_bands(bands[act]).mean(axis=0).astype(np.float64)
            if self.eq_mean is None:
                self.eq_mean, self.eq_cnt = bm, k
            else:
                self.eq_cnt += k
                self.eq_mean += (k / min(self.eq_cnt, self.eq_tau * 100)) * (bm - self.eq_mean)
        if self.eq_mean is None:
            return bands
        conf = min(1.0, self.eq_cnt / (self.eq_warm * 100))
        off = np.clip((self.eq_mean - self.eq_ref) * (self.eq_norm * self.eq * conf), -3.0, 3.0)
        return bands * np.exp(-off)[None, :]

    def push(self, samples):
        self.buf = np.concatenate((self.buf, np.asarray(samples, np.float32)))
        start = self.frames_done * HOP - self.base
        avail = (len(self.buf) - start - FRAME) // HOP + 1 if len(self.buf) - start >= FRAME else 0
        first = self.frames_done
        if avail <= 0:
            return None
        seg = self.buf[start:start + (avail - 1) * HOP + FRAME]
        bands = band_power(seg)
        frames = np.lib.stride_tricks.sliding_window_view(seg, FRAME)[::HOP]
        rms = np.sqrt(np.mean(frames[:, 176:336].astype(np.float64) ** 2, axis=1)).astype(np.float32)
        if self.eq > 0 and self.eq_ref is not None:
            bands = self._equalise(bands, rms)
        if self.xfer_gain is not None:
            bands = bands * self.xfer_gain
        floor = self.floor.process(bands)
        mask = bands > self.gamma * floor
        if self.denoise:
            dn = np.maximum(bands - self.alpha * floor, self.beta * bands)
        sm, m, cnt = masked_stream_vectors(dn if (self.denoise and self.match_denoise) else bands, mask)
        if self.denoise:
            bands = dn
        feats = normalize_bands(bands)
        self.frames_done += avail
        keep_from = self.frames_done * HOP - self.base
        self.buf = self.buf[keep_from:]
        self.base += keep_from
        return {'first': first, 'feats': feats, 'sm': sm, 'm': m, 'cnt': cnt, 'w': frame_weight(cnt), 'rms': rms}
