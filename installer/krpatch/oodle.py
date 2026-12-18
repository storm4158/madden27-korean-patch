"""Oodle Kraken through the TARGET game's own oo2core_9_win64.dll (ctypes). One loaded instance per process and path."""
import ctypes
import struct

COMPRESSOR_KRAKEN = 8
_cache = {}


class Oodle:
    def __init__(self, dll_path):
        self.path = dll_path
        dll = ctypes.WinDLL(dll_path)
        self._dll = dll
        c = dll.OodleLZ_Compress
        c.restype = ctypes.c_int
        c.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_size_t, ctypes.c_char_p, ctypes.c_int, ctypes.c_void_p,
                      ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t]
        d = dll.OodleLZ_Decompress
        d.restype = ctypes.c_int
        d.argtypes = [ctypes.c_char_p, ctypes.c_size_t, ctypes.c_char_p, ctypes.c_size_t, ctypes.c_int, ctypes.c_int,
                      ctypes.c_int, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                      ctypes.c_size_t, ctypes.c_int]
        g = dll.OodleLZ_CompressOptions_GetDefault
        g.restype = ctypes.c_void_p
        g.argtypes = [ctypes.c_int, ctypes.c_int]
        self._c, self._d, self._gd = c, d, g

    def compress(self, data, params):
        """params = [kind, level, sst, mml] or KRP2 [kind, level, sst, mml, dictionarySize, matchTableSizeLog2];
        kind 'p' = NULL options pointer, 'o' = default options with overrides (spaceSpeedTradeoffBytes at +24,
        minMatchLen at +4, dictionarySize at +20, matchTableSizeLog2 at +44). Same as make_krp2.patch_oodle (W3)."""
        kind, level, sst, mml = params[:4]
        dsz, mts = (list(params[4:6]) + [None, None])[:2]      # KRP2: optional dictionarySize, matchTableSizeLog2
        out = ctypes.create_string_buffer(len(data) + 65536)
        if kind == 'p':
            n = self._c(COMPRESSOR_KRAKEN, data, len(data), out, level, None, None, None, None, 0)
        else:
            opts = (ctypes.c_uint8 * 96)()
            ctypes.memmove(opts, self._gd(COMPRESSOR_KRAKEN, level), 96)
            if sst is not None:
                struct.pack_into('<i', opts, 24, sst)
            if mml is not None:
                struct.pack_into('<i', opts, 4, mml)
            if dsz is not None:
                struct.pack_into('<i', opts, 20, dsz)
            if mts is not None:
                struct.pack_into('<i', opts, 44, mts)
            n = self._c(COMPRESSOR_KRAKEN, data, len(data), out, level, ctypes.addressof(opts), None, None, None, 0)
        if n <= 0:
            raise RuntimeError('Oodle compress failed (%d)' % n)
        return out.raw[:n]

    def decompress(self, payload, size):
        ob = ctypes.create_string_buffer(size)
        r = self._d(payload, len(payload), ob, size, 1, 0, 0, None, 0, None, None, None, 0, 3)
        if r != size:
            raise RuntimeError('Oodle decompress %d != %d' % (r, size))
        return ob.raw[:size]


def get(dll_path):
    o = _cache.get(dll_path)
    if o is None:
        o = _cache[dll_path] = Oodle(dll_path)
    return o


class LazyOodle:
    """Loads the DLL only when a Kraken block is actually met (synthetic tests run without Oodle)."""
    def __init__(self, dll_path):
        self.path = dll_path

    def __getattr__(self, name):
        return getattr(get(self.path), name)
