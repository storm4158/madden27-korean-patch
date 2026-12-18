"""WASAPI loopback capture (pyaudiowpatch) -> blocks of `block_s` (10 ms) at the device rate.

captions_wm copy (2026-12-16): queue items are (t, x16k, (device_rate, mono_at_device_rate)); the hi-rate downmix
feeds the ID-marker detector (15-18.2 kHz), the 16 kHz audio the acoustic matcher as before.

CAP3 (2026-12-16): the capture thread only reads, downmixes and queues - x16k is None and the engine thread resamples
(a 10 ms read must never wait for the heavy acoustic path).  The host buffer is ~0.5 s instead of ~22 ms: WASAPI
loopback silently drops whatever the reader has not fetched when its buffer is full (no overflow flag), and a 22 ms
buffer lost audio whenever this thread waited a little for the GIL / a CPU core (real game 12-16 22:03: ~9 s lost in
the first 3 minutes).  Probable losses are counted: when the buffer is found full after a gap, lost += gap - held.
The thread runs at THREAD_PRIORITY_HIGHEST.  Queue full -> the block is dropped and counted (overruns).

Only playback loopback devices are opened (never a microphone).  Optional raw recording of what was captured
(16 kHz mono WAV) for offline calibration with eval tools.
"""
import queue
import sys
import threading
import time
import wave

import numpy as np

from .features import StreamResampler

THREAD_PRIORITY_ABOVE_NORMAL = 1
THREAD_PRIORITY_HIGHEST = 2


def set_thread_priority(level):
    """Windows: priority of the calling thread (cosmetic elsewhere / on failure)."""
    if sys.platform != 'win32':
        return False
    try:
        import ctypes
        k = ctypes.windll.kernel32
        return bool(k.SetThreadPriority(k.GetCurrentThread(), int(level)))
    except Exception:  # noqa: BLE001
        return False


def loopback_devices():
    """-> (list of device dicts, default device index or -1)."""
    import pyaudiowpatch as pa
    with pa.PyAudio() as audio:
        devices = list(audio.get_loopback_device_info_generator())
        try:
            default = audio.get_default_wasapi_loopback()['index']
        except (OSError, LookupError):
            default = devices[0]['index'] if devices else -1
    return devices, default


def pick_device(spec=None):
    """spec: None (default playback device), an index, or a substring of the device name."""
    devices, default = loopback_devices()
    if not devices:
        raise RuntimeError('no WASAPI loopback device')
    if spec is None or spec == '':
        return next((d for d in devices if d['index'] == default), devices[0])
    if str(spec).isdigit():
        for d in devices:
            if d['index'] == int(spec):
                return d
    for d in devices:
        if str(spec).lower() in d['name'].lower():
            return d
    raise RuntimeError(f'loopback device not found: {spec}')


class LoopbackCapture(threading.Thread):
    """Puts (t, None, (rate, mono block)) into `out` (queue.Queue).  stop() ends it.
    Stats: overruns (blocks dropped because the queue was full), overflows / lost_s (probable WASAPI buffer
    overflows and the audio lost in them), max_gap_s (longest time the reader was away from a non-empty buffer)."""

    HOST_BUF_S = 0.25          # frames_per_buffer; the WASAPI buffer then holds ~2x this (measured: 0.5 s)

    def __init__(self, device, out, record_path=None, block_s=0.1, on_error=None):
        super().__init__(daemon=True, name='loopback-capture')
        self.device, self.out, self.block_s = device, out, block_s
        self.record_path, self.on_error = record_path, on_error
        self.stop_event = threading.Event()
        self.overruns = 0
        self.overflows = 0
        self.lost_s = 0.0
        self.max_gap_s = 0.0
        self.host_latency_s = None

    def stop(self):
        self.stop_event.set()

    def run(self):
        import pyaudiowpatch as pa
        set_thread_priority(THREAD_PRIORITY_HIGHEST)
        rec = None
        try:
            with pa.PyAudio() as audio:
                ch = max(1, min(2, int(self.device['maxInputChannels'])))
                rate = int(self.device['defaultSampleRate'])
                block = int(rate * self.block_s)
                rs = None
                if self.record_path:
                    rs = StreamResampler(rate)
                    rec = wave.open(self.record_path, 'wb')
                    rec.setnchannels(1); rec.setsampwidth(2); rec.setframerate(16000)
                fpb = max(block, int(rate * self.HOST_BUF_S))
                with audio.open(format=pa.paFloat32, channels=ch, rate=rate, input=True,
                                input_device_index=self.device['index'], frames_per_buffer=fpb) as stream:
                    try:
                        self.host_latency_s = float(stream.get_input_latency())
                    except Exception:  # noqa: BLE001
                        self.host_latency_s = None
                    cap = int((self.host_latency_s or 2 * fpb / rate) * rate)
                    t_empty = time.monotonic()      # last time the buffer was found (almost) drained
                    while not self.stop_event.is_set():
                        avail = stream.get_read_available()
                        now = time.monotonic()
                        if avail < block:
                            t_empty = now
                            time.sleep(0.004)
                            continue
                        gap = now - t_empty
                        if gap > self.max_gap_s:
                            self.max_gap_s = gap
                        if avail >= cap - block:          # buffer full: what came in beyond it was dropped
                            self.overflows += 1
                            self.lost_s += max(0.0, gap - avail / rate)
                        n = min(avail // block, 100) * block
                        raw = stream.read(n, exception_on_overflow=False)
                        pcm = np.frombuffer(raw, dtype=np.float32).reshape(-1, ch)
                        mono = pcm.mean(axis=1, dtype=np.float32) if ch > 1 else pcm[:, 0].copy()
                        if rec is not None:
                            x = rs.push(mono)
                            rec.writeframes((np.clip(x, -1, 1) * 32767).astype(np.int16).tobytes())
                        t = time.monotonic()
                        for b in range(0, len(mono), block):
                            try:
                                self.out.put_nowait((t, None, (rate, mono[b:b + block])))
                            except queue.Full:
                                self.overruns += 1
                        if n < avail - block:             # more than we took: go on at once
                            continue
                        t_empty = time.monotonic()
        except Exception as exc:  # noqa: BLE001
            if self.on_error:
                self.on_error(f'capture failed: {exc}')
        finally:
            if rec is not None:
                rec.close()


def read_wav(path):
    """-> (mono float32 samples, rate).  RIFF/WAVE with PCM 16/24/32-bit or IEEE float32 (what ffmpeg writes), any
    channel count (averaged to mono).  Used by FileReplay when PyAV is not installed."""
    import struct
    with open(path, 'rb') as f:
        data = f.read()
    if data[:4] != b'RIFF' or data[8:12] != b'WAVE':
        raise ValueError('not a WAV file (the v0.2 build has no PyAV; convert with ffmpeg: -c:a pcm_f32le x.wav)')
    pos, fmt, raw = 12, None, None
    while pos + 8 <= len(data):
        cid, size = data[pos:pos + 4], struct.unpack_from('<I', data, pos + 4)[0]
        body = pos + 8
        if cid == b'fmt ':
            tag, ch, rate, _br, _ba, bits = struct.unpack_from('<HHIIHH', data, body)
            if tag == 0xFFFE and size >= 26:         # WAVE_FORMAT_EXTENSIBLE: real tag in the sub-format GUID
                tag = struct.unpack_from('<H', data, body + 24)[0]
            fmt = (tag, ch, rate, bits)
        elif cid == b'data':
            raw = data[body:body + size] if size != 0xFFFFFFFF else data[body:]
            break
        pos = body + size + (size & 1)
    if fmt is None or raw is None:
        raise ValueError('WAV without fmt/data chunk')
    tag, ch, rate, bits = fmt
    if tag == 3 and bits == 32:
        x = np.frombuffer(raw[:len(raw) // 4 * 4], dtype='<f4').astype(np.float32)
    elif tag == 1 and bits == 16:
        x = np.frombuffer(raw[:len(raw) // 2 * 2], dtype='<i2').astype(np.float32) / 32768.0
    elif tag == 1 and bits == 32:
        x = np.frombuffer(raw[:len(raw) // 4 * 4], dtype='<i4').astype(np.float32) / 2147483648.0
    elif tag == 1 and bits == 24:
        n = len(raw) // 3
        b = np.frombuffer(raw[:n * 3], dtype=np.uint8).reshape(n, 3).astype(np.int32)
        v = b[:, 0] | (b[:, 1] << 8) | (b[:, 2] << 16)
        x = (np.where(v >= 1 << 23, v - (1 << 24), v)).astype(np.float32) / 8388608.0
    else:
        raise ValueError(f'unsupported WAV format tag={tag} bits={bits}')
    if ch > 1:
        x = x[:len(x) // ch * ch].reshape(-1, ch).mean(axis=1, dtype=np.float32)
    return np.ascontiguousarray(x, dtype=np.float32), int(rate)


class FileReplay(threading.Thread):
    """Feeds an audio file (any rate/format PyAV reads) in real time, as if it were captured (same queue items and
    the same drop-when-full behaviour as LoopbackCapture)."""

    def __init__(self, path, out, speed=1.0, block_s=0.1, on_done=None):
        super().__init__(daemon=True, name='file-replay')
        self.path, self.out, self.speed, self.block_s, self.on_done = path, out, speed, block_s, on_done
        self.stop_event = threading.Event()
        self.overruns = 0
        self.overflows = 0
        self.lost_s = 0.0
        self.max_gap_s = 0.0
        self.late_s = 0.0          # how late the feeder itself got (it should stay ~0)

    def stop(self):
        self.stop_event.set()

    def run(self):
        set_thread_priority(THREAD_PRIORITY_HIGHEST)
        try:
            import av
        except ImportError:                      # v0.2 distribution: no PyAV; replays read WAV files (see read_wav)
            av = None
        if av is None:
            x, rate = read_wav(self.path)
        else:
            with av.open(self.path) as f:
                st = f.streams.audio[0]
                rate = st.rate
                # downmix to mono float through PyAV: packed (interleaved) stereo comes back as shape (1, 2*n),
                # so averaging axis 0 would keep both channels interleaved (= half-speed audio)
                res = av.audio.resampler.AudioResampler(format='flt', layout='mono', rate=rate)
                parts = []
                for fr in f.decode(audio=0):
                    for o in res.resample(fr):
                        parts.append(o.to_ndarray().reshape(-1))
                for o in res.resample(None):
                    parts.append(o.to_ndarray().reshape(-1))
            x = np.concatenate(parts).astype(np.float32)
        block = int(rate * self.block_s)
        t0 = time.monotonic()
        for k, b in enumerate(range(0, len(x), block)):
            if self.stop_event.is_set():
                break
            due = t0 + k * self.block_s / self.speed
            delay = due - time.monotonic()
            if delay > 0:
                self.stop_event.wait(delay)
            else:
                self.late_s = max(self.late_s, -delay)
            xb = x[b:b + block]
            try:
                self.out.put_nowait((time.monotonic(), None, (rate, xb)))
            except queue.Full:
                self.overruns += 1
        if self.on_done:
            self.on_done()
