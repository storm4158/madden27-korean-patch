"""WASAPI loopback capture (pyaudiowpatch) -> blocks of `block_s` (10 ms) at the device rate.

Since 2026-12-16 queue items are (t, x16k, (device_rate, mono_at_device_rate)); the hi-rate downmix
feeds the ID-marker detector (15-18.2 kHz), the 16 kHz audio the acoustic matcher as before.

CAP3 (2026-12-16): the capture thread only reads, downmixes and queues - x16k is None and the engine thread resamples
(a 10 ms read must never wait for the heavy acoustic path).  The host buffer is ~0.5 s instead of ~22 ms: WASAPI
loopback silently drops whatever the reader has not fetched when its buffer is full (no overflow flag), and a 22 ms
buffer lost audio whenever this thread waited a little for the GIL / a CPU core (real game 12-16 22:03: ~9 s lost in
the first 3 minutes).  Probable losses are counted: when the buffer is found full after a gap, lost += gap - held.
The thread runs at THREAD_PRIORITY_HIGHEST.  Queue full -> the block is dropped and counted (overruns).

2026-12-23: the capture follows the default playback device, comes back after device loss, and opens 5.1 / 7.1
devices (see LoopbackCapture, downmix).

Only playback loopback devices are opened (never a microphone).  Optional raw recording of what was captured
(16 kHz mono WAV) for offline calibration with eval tools.
"""
import logging
import queue
import sys
import threading
import time
import wave

import numpy as np

from .features import StreamResampler

log = logging.getLogger('kocap')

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


class NoDevice(RuntimeError):
    """There is no (matching) playback device at the moment."""


def _devices(audio):
    devices = list(audio.get_loopback_device_info_generator())
    try:
        default = audio.get_default_wasapi_loopback()['index']
    except (OSError, LookupError):
        default = devices[0]['index'] if devices else -1
    return devices, default


def _pick(audio, spec=None):
    """spec: None (default playback device), an index, or a substring of the device name."""
    devices, default = _devices(audio)
    if not devices:
        raise NoDevice('no WASAPI loopback device')
    if spec is None or spec == '':
        return next((d for d in devices if d['index'] == default), devices[0])
    if str(spec).isdigit():
        for d in devices:
            if d['index'] == int(spec):
                return d
    for d in devices:
        if str(spec).lower() in d['name'].lower():
            return d
    raise NoDevice(f'loopback device not found: {spec}')


def loopback_devices():
    """-> (list of device dicts, default device index or -1)."""
    import pyaudiowpatch as pa
    with pa.PyAudio() as audio:
        return _devices(audio)


def pick_device(spec=None):
    import pyaudiowpatch as pa
    with pa.PyAudio() as audio:
        return _pick(audio, spec)


def downmix(pcm):
    """[n, ch] float32 -> what the marker detector listens to.
    1-2 channels: mono (average), as always.  More (5.1 / 7.1): two signals, [n, 2] = (front left + right) / 2 and the
    third channel (centre on 5.1 / 7.1), each decoded on its own.  The channels are not all averaged because the marker
    is at 15-18 kHz: the same line a few ms later in the surround speakers cancels it (test 2026-12-23, 148 marked
    lines: average of all 8 channels read 74, front pair + centre 147; line only in the centre: 134 vs 147)."""
    ch = pcm.shape[1]
    if ch == 1:
        return pcm[:, 0].copy()
    if ch == 2:
        return pcm.mean(axis=1, dtype=np.float32)
    return np.stack([pcm[:, :2].mean(axis=1, dtype=np.float32), pcm[:, 2]], axis=1)


class DefaultDeviceWatch(threading.Thread):
    """Windows default playback device ID, asked every `poll_s` in its own thread (Core Audio, ctypes only): PortAudio
    keeps the device list of the moment it was initialised, so it never reports a change.
    current() -> endpoint ID, '' = there is no playback device, None = not known (no COM; then only read errors
    make the capture re-open)."""

    def __init__(self, poll_s=1.0):
        super().__init__(daemon=True, name='device-watch')
        self.poll_s = poll_s
        self.stop_event = threading.Event()
        self.ready = threading.Event()
        self._id = None

    def current(self):
        return self._id

    def stop(self):
        self.stop_event.set()

    def run(self):
        try:
            self._poll_loop()
        except Exception:  # noqa: BLE001
            log.exception('default-device watch off (a device change is then noticed by read errors only)')
            self._id = None
        finally:
            self.ready.set()

    def _poll_loop(self):
        import ctypes
        from ctypes import wintypes
        import uuid
        ole = ctypes.OleDLL('ole32')
        HR = ctypes.c_long
        clsid = (ctypes.c_ubyte * 16).from_buffer_copy(uuid.UUID('{BCDE0395-E52F-467C-8E3D-C4579291692E}').bytes_le)
        iid = (ctypes.c_ubyte * 16).from_buffer_copy(uuid.UUID('{A95664D2-9614-4F35-A746-DE8DB63617E6}').bytes_le)

        def method(obj, slot, *types):
            vt = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
            return ctypes.WINFUNCTYPE(HR, ctypes.c_void_p, *types)(vt[slot])

        free = ole.CoTaskMemFree
        free.argtypes, free.restype = [ctypes.c_void_p], None
        ole.CoInitializeEx(None, 0)                      # COINIT_MULTITHREADED
        enum = ctypes.c_void_p()
        try:
            ole.CoCreateInstance(ctypes.byref(clsid), None, 1, ctypes.byref(iid), ctypes.byref(enum))
            get_default = method(enum, 4, wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p))
            while True:
                dev = ctypes.c_void_p()
                hr = get_default(enum, 0, 1, ctypes.byref(dev))     # eRender, eMultimedia (what PortAudio uses)
                if hr == 0 and dev:
                    try:
                        s = ctypes.c_void_p()
                        if method(dev, 5, ctypes.POINTER(ctypes.c_void_p))(dev, ctypes.byref(s)) == 0 and s:
                            self._id = ctypes.wstring_at(s.value)
                            free(s)
                    finally:
                        method(dev, 2)(dev)              # Release
                elif (hr & 0xFFFFFFFF) == 0x80070490:    # E_NOTFOUND: no playback device at all
                    self._id = ''
                self.ready.set()
                if self.stop_event.wait(self.poll_s):
                    return
        finally:
            if enum:
                method(enum, 2)(enum)
            ole.CoUninitialize()


class CaptureLost(Exception):
    """The open stream is gone (device unplugged, format changed, audio service restarted ...)."""


class LoopbackCapture(threading.Thread):
    """Puts (t, None, (rate, block)) into `out` (queue.Queue); block = mono, or [n, 2] on devices with more than two
    channels (see downmix).  stop() ends it.

    2026-12-23: follows the default playback device and survives device loss.  The stream is re-opened when the Windows
    default changes (headset in / out), when reading fails, or when the device format changes; without a device the
    thread waits (retry after 0.5 s, then up to 3 s, at once when a default device appears).  After every break
    (t, None, (0, reason)) goes into `out`, so the detector starts afresh and never joins audio across the gap.
    A given `spec` (index or name part, --device) is re-opened the same way but does not follow the default.
    state: 'starting' / 'listening' / 'reopening' / 'no_device' / 'stopped'; beat = last time this thread was alive.

    Stats: overruns (blocks dropped because the queue was full), overflows / lost_s (probable WASAPI buffer
    overflows and the audio lost in them), max_gap_s (longest time the reader was away from a non-empty buffer),
    reopens."""

    HOST_BUF_S = 0.25          # frames_per_buffer; the WASAPI buffer then holds ~2x this (measured: 0.5 s)
    RETRY_S = (0.5, 1.0, 2.0, 3.0)
    CHECK_S = 0.5              # how often the open stream is checked against the default device
    SETTLE_S = 0.3             # after a change of default (Windows often switches twice in a row)

    def __init__(self, spec, out, record_path=None, block_s=0.1, on_error=None, pa=None, watch=None):
        super().__init__(daemon=True, name='loopback-capture')
        self.spec = spec['name'] if isinstance(spec, dict) else (spec or None)
        self.out, self.block_s = out, block_s
        self.record_path, self.on_error = record_path, on_error
        self._pa, self.watch = pa, watch
        self.stop_event = threading.Event()
        self.overruns = 0
        self.overflows = 0
        self.lost_s = 0.0
        self.max_gap_s = 0.0
        self.host_latency_s = None
        self.reopens = 0
        self.device = None                       # info of the open device
        self.channels = self.rate = 0
        self.state, self.state_t = 'starting', time.monotonic()
        self.beat = time.monotonic()
        self.last_error = ''
        self._rec = self._rec_rs = None

    def stop(self):
        self.stop_event.set()

    def _set(self, state):
        if state != self.state:
            self.state, self.state_t = state, time.monotonic()

    def _default_id(self):
        return self.watch.current() if self.watch is not None and self.spec is None else None

    def _open(self, pa, audio, dev, rate, fpb):
        """-> (stream, channels).  WASAPI shared mode only opens the device's own channel count (PortAudio converts
        just 1 <-> 2), so 5.1 / 7.1 devices are opened with all channels."""
        native = max(1, int(dev['maxInputChannels']))
        err = None
        for ch in ([native] if native <= 2 else [native, 2]):
            try:
                return audio.open(format=pa.paFloat32, channels=ch, rate=rate, input=True,
                                  input_device_index=dev['index'], frames_per_buffer=fpb), ch
            except Exception as exc:  # noqa: BLE001
                err = err or exc
        raise err

    def run(self):
        set_thread_priority(THREAD_PRIORITY_HIGHEST)
        own_watch = None
        if self.watch is None and self.spec is None and sys.platform == 'win32':
            self.watch = own_watch = DefaultDeviceWatch()
            own_watch.start()
            own_watch.ready.wait(3)
        tries, told = 0, ''
        try:
            while not self.stop_event.is_set():
                self.beat = t0 = time.monotonic()
                opened = self.reopens
                want = self._default_id()
                settle = 0.0
                try:
                    if want == '':
                        raise NoDevice('no playback device')
                    why = self._session(want)            # returns on stop or when the default device changed
                    settle = self.SETTLE_S
                    self._set('reopening')
                except NoDevice as exc:
                    why = str(exc)
                    self._set('no_device')
                except Exception as exc:  # noqa: BLE001
                    why = f'{type(exc).__name__}: {exc}'
                    self._set('reopening' if self.state in ('listening', 'reopening') else 'no_device')
                if self.stop_event.is_set():
                    break
                self.last_error = why
                was_open = self.reopens != opened
                if was_open:
                    try:
                        self.out.put_nowait((time.monotonic(), None, (0, why)))      # break: detector restarts
                    except queue.Full:
                        pass                             # (the engine keeps the break itself, see _SplitQueue)
                    if time.monotonic() - t0 > 10:
                        tries, told = 0, ''
                if settle and was_open:
                    log.info('capture: %s; re-opening', why)
                    self.stop_event.wait(settle)
                    continue
                if why != told:                          # one line per kind of failure, not one per try
                    told = why
                    log.warning('capture: %s; waiting for the device', why)
                    if self.on_error:
                        self.on_error(f'capture failed: {why}')
                wait = self.RETRY_S[min(tries, len(self.RETRY_S) - 1)]
                tries += 1
                if tries > 3 and self.state == 'reopening':
                    self._set('no_device')
                end = time.monotonic() + wait
                while time.monotonic() < end and not self.stop_event.wait(0.1):
                    self.beat = time.monotonic()
                    now_id = self._default_id()
                    if now_id and now_id != want:        # a (new) default device appeared: try at once
                        tries = 0
                        self.stop_event.wait(self.SETTLE_S)
                        break
        finally:
            self._set('stopped')
            if own_watch is not None:
                own_watch.stop()
            if self._rec is not None:
                self._rec.close()

    def _session(self, want):
        """One open stream.  -> reason text when the default device changed (or stop); raises when it is lost."""
        pa = self._pa
        if pa is None:
            import pyaudiowpatch as pa
        with pa.PyAudio() as audio:              # a new instance = a fresh device list
            dev = _pick(audio, self.spec)
            rate = int(dev['defaultSampleRate'])
            block = int(rate * self.block_s)
            fpb = max(block, int(rate * self.HOST_BUF_S))
            stream, ch = self._open(pa, audio, dev, rate, fpb)
            with stream:
                self.device, self.channels, self.rate = dev, ch, rate
                self.reopens += 1
                log.info('loopback device: %s (%d Hz, %d ch%s)', dev['name'], rate, ch,
                         '; markers read from front L+R and channel 3' if ch > 2 else '')
                if self.record_path:
                    self._rec_rs = StreamResampler(rate)
                    if self._rec is None:
                        self._rec = wave.open(self.record_path, 'wb')
                        self._rec.setnchannels(1); self._rec.setsampwidth(2); self._rec.setframerate(16000)
                try:
                    self.host_latency_s = float(stream.get_input_latency())
                except Exception:  # noqa: BLE001
                    self.host_latency_s = None
                cap = int((self.host_latency_s or 2 * fpb / rate) * rate)
                self._set('listening')
                t_empty = t_check = time.monotonic()     # t_empty: last time the buffer was found (almost) drained
                while not self.stop_event.is_set():
                    avail = stream.get_read_available()
                    now = self.beat = time.monotonic()
                    if avail < 0:                        # PyAudio hands PortAudio's error code back as a number
                        raise CaptureLost(f'device lost (PortAudio {avail})')
                    if now - t_check >= self.CHECK_S:
                        t_check = now
                        cur = self._default_id()
                        if cur is not None and cur != want:
                            if cur == '':
                                raise CaptureLost('no playback device any more')
                            if want is not None:
                                return 'default playback device changed'
                            want = cur
                        if not stream.is_active():
                            raise CaptureLost('stream stopped')
                    if avail < block:
                        t_empty = now
                        time.sleep(0.004)
                        continue
                    gap = now - t_empty
                    if gap > self.max_gap_s:
                        self.max_gap_s = gap
                    if avail >= cap - block:             # buffer full: what came in beyond it was dropped
                        self.overflows += 1
                        self.lost_s += max(0.0, gap - avail / rate)
                    n = min(avail // block, 100) * block
                    raw = stream.read(n, exception_on_overflow=False)
                    pcm = np.frombuffer(raw, dtype=np.float32).reshape(-1, ch)
                    x = downmix(pcm)
                    if self._rec is not None:
                        y = self._rec_rs.push(x if x.ndim == 1 else x.mean(axis=1, dtype=np.float32))
                        self._rec.writeframes((np.clip(y, -1, 1) * 32767).astype(np.int16).tobytes())
                    t = time.monotonic()
                    for b in range(0, len(x), block):
                        try:
                            self.out.put_nowait((t, None, (rate, x[b:b + block])))
                        except queue.Full:
                            self.overruns += 1
                    if n < avail - block:                # more than we took: go on at once
                        continue
                    t_empty = time.monotonic()
        return 'stopped'


def read_wav(path):
    """-> (mono float32 samples, rate).  RIFF/WAVE with PCM 16/24/32-bit or IEEE float32 (what ffmpeg writes), any
    channel count (mono, or two signals for more than 2 channels: downmix).  Used by FileReplay when PyAV is not installed."""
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
        x = downmix(x[:len(x) // ch * ch].reshape(-1, ch))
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
