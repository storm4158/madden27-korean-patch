"""모니터 화면 캡처(게임 프로세스를 열거나 건드리지 않음).

- DxgiCapture: DXGI Desktop Duplication(IDXGIOutput1::DuplicateOutput)으로 '모니터 전체'를 복사합니다.
  운영체제가 합성한 화면을 받으므로 게임 프로세스·메모리에 접근하지 않습니다.
  WDA_EXCLUDEFROMCAPTURE를 건 우리 창(패널·오버레이)은 이 캡처에 나타나지 않습니다.
- GdiCapture: DXGI가 안 될 때 쓰는 대안(화면 DC BitBlt).
순수 ctypes(COM vtable 직접 호출)라 추가 패키지가 필요 없습니다.
"""
from __future__ import annotations

import ctypes
import uuid
from ctypes import POINTER, WINFUNCTYPE, byref, c_long, c_uint, c_ulong, c_ushort, c_ubyte, c_void_p
from ctypes import wintypes as w

from PIL import Image

HRESULT = c_long
DXGI_ERROR_WAIT_TIMEOUT = 0x887A0027 - (1 << 32)
DXGI_ERROR_ACCESS_LOST = 0x887A0026 - (1 << 32)
DXGI_ERROR_NOT_FOUND = 0x887A0002 - (1 << 32)


class GUID(ctypes.Structure):
    _fields_ = [("Data1", c_ulong), ("Data2", c_ushort), ("Data3", c_ushort), ("Data4", c_ubyte * 8)]

    @classmethod
    def of(cls, s: str):
        g = cls()
        ctypes.memmove(byref(g), uuid.UUID(s).bytes_le, 16)
        return g


IID_IDXGIFactory1 = GUID.of("770aae78-f26f-4dba-a829-253c83d1b387")
IID_IDXGIOutput1 = GUID.of("00cddea8-939b-4b83-a340-a685226666cc")
IID_ID3D11Texture2D = GUID.of("6f15aaf2-d208-4e89-9ab4-489535d34f9c")


class DXGI_OUTPUT_DESC(ctypes.Structure):
    _fields_ = [("DeviceName", w.WCHAR * 32), ("DesktopCoordinates", w.RECT), ("AttachedToDesktop", w.BOOL),
                ("Rotation", c_uint), ("Monitor", w.HMONITOR)]


class DXGI_OUTDUPL_FRAME_INFO(ctypes.Structure):
    _fields_ = [("LastPresentTime", ctypes.c_longlong), ("LastMouseUpdateTime", ctypes.c_longlong),
                ("AccumulatedFrames", c_uint), ("RectsCoalesced", w.BOOL), ("ProtectedContentMaskedOut", w.BOOL),
                ("PointerX", c_long), ("PointerY", c_long), ("PointerVisible", w.BOOL),
                ("TotalMetadataBufferSize", c_uint), ("PointerShapeBufferSize", c_uint)]


class D3D11_TEXTURE2D_DESC(ctypes.Structure):
    _fields_ = [("Width", c_uint), ("Height", c_uint), ("MipLevels", c_uint), ("ArraySize", c_uint),
                ("Format", c_uint), ("SampleCount", c_uint), ("SampleQuality", c_uint), ("Usage", c_uint),
                ("BindFlags", c_uint), ("CPUAccessFlags", c_uint), ("MiscFlags", c_uint)]


class D3D11_MAPPED_SUBRESOURCE(ctypes.Structure):
    _fields_ = [("pData", c_void_p), ("RowPitch", c_uint), ("DepthPitch", c_uint)]


def _vcall(obj, idx, *argtypes, restype=HRESULT):
    """COM 객체(obj: 정수 포인터)의 vtable idx번 함수."""
    vtbl = ctypes.cast(c_void_p(obj), POINTER(POINTER(c_void_p)))[0]
    fn = WINFUNCTYPE(restype, c_void_p, *argtypes)(vtbl[idx])
    return lambda *a: fn(obj, *a)


def _check(hr, what):
    if hr < 0:
        raise OSError(f"{what} 실패: HRESULT 0x{hr & 0xFFFFFFFF:08X}")
    return hr


def _release(obj):
    if obj:
        _vcall(obj, 2, restype=c_ulong)()


def list_outputs():
    """[(어댑터 번호, 출력 번호, 장치 이름, (left, top, right, bottom))]"""
    dxgi = ctypes.windll.dxgi
    fac = c_void_p()
    _check(dxgi.CreateDXGIFactory1(byref(IID_IDXGIFactory1), byref(fac)), "CreateDXGIFactory1")
    out = []
    try:
        ai = 0
        while True:
            ad = c_void_p()
            if _vcall(fac.value, 12, c_uint, POINTER(c_void_p))(ai, byref(ad)) < 0:
                break
            oi = 0
            while True:
                op = c_void_p()
                if _vcall(ad.value, 7, c_uint, POINTER(c_void_p))(oi, byref(op)) < 0:
                    break
                d = DXGI_OUTPUT_DESC()
                _vcall(op.value, 7, POINTER(DXGI_OUTPUT_DESC))(byref(d))
                r = d.DesktopCoordinates
                out.append((ai, oi, d.DeviceName, (r.left, r.top, r.right, r.bottom)))
                _release(op.value)
                oi += 1
            _release(ad.value)
            ai += 1
    finally:
        _release(fac.value)
    return out


class DxgiCapture:
    def __init__(self, monitor: int = 0):
        self.monitor = monitor
        self.last: Image.Image | None = None
        self._init()

    def _init(self):
        dxgi = ctypes.windll.dxgi
        d3d = ctypes.windll.d3d11
        self.fac = c_void_p(); self.ad = c_void_p(); self.op = c_void_p(); self.op1 = c_void_p()
        self.dev = c_void_p(); self.ctx = c_void_p(); self.dup = c_void_p(); self.stage = c_void_p()
        _check(dxgi.CreateDXGIFactory1(byref(IID_IDXGIFactory1), byref(self.fac)), "CreateDXGIFactory1")
        n = 0; found = False
        ai = 0
        while not found:
            ad = c_void_p()
            if _vcall(self.fac.value, 12, c_uint, POINTER(c_void_p))(ai, byref(ad)) < 0:
                break
            oi = 0
            while True:
                op = c_void_p()
                if _vcall(ad.value, 7, c_uint, POINTER(c_void_p))(oi, byref(op)) < 0:
                    break
                if n == self.monitor:
                    self.ad, self.op, found = ad, op, True
                    break
                _release(op.value); n += 1; oi += 1
            if not found:
                _release(ad.value)
            ai += 1
        if not found:
            raise OSError(f"모니터 {self.monitor}번을 찾지 못했습니다")
        d = DXGI_OUTPUT_DESC()
        _vcall(self.op.value, 7, POINTER(DXGI_OUTPUT_DESC))(byref(d))
        r = d.DesktopCoordinates
        self.rect = (r.left, r.top, r.right, r.bottom)
        fl = c_uint()
        _check(d3d.D3D11CreateDevice(self.ad, 0, None, 0, None, 0, 7, byref(self.dev), byref(fl), byref(self.ctx)),
               "D3D11CreateDevice")
        _check(_vcall(self.op.value, 0, POINTER(GUID), POINTER(c_void_p))(byref(IID_IDXGIOutput1), byref(self.op1)),
               "QueryInterface(IDXGIOutput1)")
        _check(_vcall(self.op1.value, 22, c_void_p, POINTER(c_void_p))(self.dev, byref(self.dup)), "DuplicateOutput")

    def _seed(self):
        g = GdiCapture.__new__(GdiCapture)
        g.rect = self.rect; g.last = None
        self.last = g.grab()
        return self.last

    def close(self):
        for o in ("stage", "dup", "op1", "ctx", "dev", "op", "ad", "fac"):
            v = getattr(self, o, None)
            if v is not None and v.value:
                _release(v.value)
                setattr(self, o, c_void_p())

    def grab(self, timeout_ms: int = 200) -> Image.Image | None:
        """바뀐 화면이 있으면 새로 복사, 없으면 직전 화면을 돌려줍니다."""
        info = DXGI_OUTDUPL_FRAME_INFO(); res = c_void_p()
        hr = _vcall(self.dup.value, 8, c_uint, POINTER(DXGI_OUTDUPL_FRAME_INFO), POINTER(c_void_p))(
            timeout_ms, byref(info), byref(res))
        if hr == DXGI_ERROR_WAIT_TIMEOUT:
            return self.last if self.last is not None else self._seed()
        if hr == DXGI_ERROR_ACCESS_LOST:     # 해상도 변경·전체 화면 전환 등 → 다시 만듦
            self.close(); self._init()
            return self.last
        _check(hr, "AcquireNextFrame")
        try:
            if info.LastPresentTime == 0:
                # 화면 내용이 아직 안 왔음(복제 시작 직후 첫 프레임이나 마우스만 움직인 경우).
                # 화면이 멈춰 있으면 DXGI는 새 프레임을 주지 않으므로 처음 한 번은 GDI로 채웁니다.
                return self.last if self.last is not None else self._seed()
            tex = c_void_p()
            _check(_vcall(res.value, 0, POINTER(GUID), POINTER(c_void_p))(byref(IID_ID3D11Texture2D), byref(tex)),
                   "QueryInterface(ID3D11Texture2D)")
            try:
                desc = D3D11_TEXTURE2D_DESC()
                _vcall(tex.value, 10, POINTER(D3D11_TEXTURE2D_DESC), restype=None)(byref(desc))
                if not self.stage.value:
                    sd = D3D11_TEXTURE2D_DESC(desc.Width, desc.Height, 1, 1, desc.Format, 1, 0, 3, 0, 0x20000, 0)
                    _check(_vcall(self.dev.value, 5, POINTER(D3D11_TEXTURE2D_DESC), c_void_p, POINTER(c_void_p))(
                        byref(sd), None, byref(self.stage)), "CreateTexture2D")
                    self.size = (desc.Width, desc.Height)
                _vcall(self.ctx.value, 47, c_void_p, c_void_p, restype=None)(self.stage, tex)
                m = D3D11_MAPPED_SUBRESOURCE()
                _check(_vcall(self.ctx.value, 14, c_void_p, c_uint, c_uint, c_uint, POINTER(D3D11_MAPPED_SUBRESOURCE))(
                    self.stage, 0, 1, 0, byref(m)), "Map")
                try:
                    W, H = self.size
                    buf = ctypes.string_at(m.pData, m.RowPitch * H)
                    img = Image.frombuffer("RGBA", (W, H), buf, "raw", "BGRA", m.RowPitch, 1).convert("RGB")
                finally:
                    _vcall(self.ctx.value, 15, c_void_p, c_uint, restype=None)(self.stage, 0)
                self.last = img
                return img
            finally:
                _release(tex.value)
        finally:
            _release(res.value)
            _vcall(self.dup.value, 14)()


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("biSize", w.DWORD), ("biWidth", w.LONG), ("biHeight", w.LONG), ("biPlanes", w.WORD),
                ("biBitCount", w.WORD), ("biCompression", w.DWORD), ("biSizeImage", w.DWORD),
                ("biXPelsPerMeter", w.LONG), ("biYPelsPerMeter", w.LONG), ("biClrUsed", w.DWORD), ("biClrImportant", w.DWORD)]


class GdiCapture:
    """대안: 화면 DC를 BitBlt로 복사(DXGI가 실패할 때)."""

    def __init__(self, monitor: int = 0):
        outs = list_outputs()
        self.rect = outs[monitor][3] if outs and monitor < len(outs) else (
            0, 0, ctypes.windll.user32.GetSystemMetrics(0), ctypes.windll.user32.GetSystemMetrics(1))
        self.last = None

    def grab(self, timeout_ms: int = 0):
        u, g = ctypes.windll.user32, ctypes.windll.gdi32
        x0, y0, x1, y1 = self.rect
        W, H = x1 - x0, y1 - y0
        sdc = u.GetDC(None); mdc = g.CreateCompatibleDC(sdc); bmp = g.CreateCompatibleBitmap(sdc, W, H)
        old = g.SelectObject(mdc, bmp)
        g.BitBlt(mdc, 0, 0, W, H, sdc, x0, y0, 0x00CC0020 | 0x40000000)
        bi = BITMAPINFOHEADER(ctypes.sizeof(BITMAPINFOHEADER), W, -H, 1, 32, 0, 0, 0, 0, 0, 0)
        buf = ctypes.create_string_buffer(W * H * 4)
        g.GetDIBits(mdc, bmp, 0, H, buf, byref(bi), 0)
        g.SelectObject(mdc, old); g.DeleteObject(bmp); g.DeleteDC(mdc); u.ReleaseDC(None, sdc)
        self.last = Image.frombuffer("RGBA", (W, H), buf.raw, "raw", "BGRA", 0, 1).convert("RGB")
        return self.last

    def close(self):
        pass


def make_capture(backend: str = "dxgi", monitor: int = 0):
    if backend == "dxgi":
        try:
            return DxgiCapture(monitor)
        except OSError as e:
            print(f"[캡처] DXGI 실패({e}) → GDI로 대체", flush=True)
    return GdiCapture(monitor)
