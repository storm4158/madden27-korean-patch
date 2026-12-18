"""창 하나만 캡처하는 Windows Graphics Capture(WGC) — R1 녹화용 모드(2026-12-18).

왜 필요한가
- 기본 모드는 모니터 전체를 DXGI Desktop Duplication으로 읽고, 오버레이 창에 WDA_EXCLUDEFROMCAPTURE를 걸어
  자기 한글 상자를 다시 읽지 않습니다. 그런데 그 설정은 OBS·Game Bar 같은 모든 화면 캡처에서도 상자를 뺍니다.
- 녹화용 모드에서는 오버레이 창의 캡처 제외를 풀고(OBS 디스플레이 캡처에 상자가 찍힘), 오버레이 자신은
  WGC로 '게임 창(HWND) 하나'만 캡처합니다. WGC 창 캡처는 그 창이 스스로 그린 내용만 주므로 위에 겹친
  오버레이 창은 들어오지 않습니다(창을 숨겼다 다시 보이는 방식이 아니라 깜빡임이 없음).

게임 프로세스를 열거나 메모리를 읽지 않습니다(운영체제 화면 합성기(DWM)에 창 내용 사본을 요청할 뿐).
순수 ctypes(WinRT/COM vtable 직접 호출)라 추가 패키지가 필요 없습니다. Windows 10 1903 이상.
vtable 번호·IID는 Windows SDK 10.0.26100 헤더(cppwinrt windows.graphics.capture.0.h,
Windows.Graphics.Capture.Interop.h, windows.graphics.directx.direct3d11.interop.h)에서 옮겼습니다.
"""
from __future__ import annotations

import ctypes
import time
import uuid
from ctypes import POINTER, WINFUNCTYPE, byref, c_int32, c_long, c_uint, c_ulong, c_ushort, c_ubyte, c_void_p
from ctypes import wintypes as w

from PIL import Image

HRESULT = c_long


class GUID(ctypes.Structure):
    _fields_ = [("Data1", c_ulong), ("Data2", c_ushort), ("Data3", c_ushort), ("Data4", c_ubyte * 8)]

    @classmethod
    def of(cls, s: str):
        g = cls()
        ctypes.memmove(byref(g), uuid.UUID(s).bytes_le, 16)
        return g


class SizeInt32(ctypes.Structure):
    _fields_ = [("Width", c_int32), ("Height", c_int32)]


class D3D11_TEXTURE2D_DESC(ctypes.Structure):
    _fields_ = [("Width", c_uint), ("Height", c_uint), ("MipLevels", c_uint), ("ArraySize", c_uint),
                ("Format", c_uint), ("SampleCount", c_uint), ("SampleQuality", c_uint), ("Usage", c_uint),
                ("BindFlags", c_uint), ("CPUAccessFlags", c_uint), ("MiscFlags", c_uint)]


class D3D11_MAPPED_SUBRESOURCE(ctypes.Structure):
    _fields_ = [("pData", c_void_p), ("RowPitch", c_uint), ("DepthPitch", c_uint)]


class D3D11_BOX(ctypes.Structure):
    _fields_ = [("left", c_uint), ("top", c_uint), ("front", c_uint), ("right", c_uint), ("bottom", c_uint),
                ("back", c_uint)]


IID_IGraphicsCaptureItemInterop = GUID.of("3628E81B-3CAC-4C60-B7F4-23CE0E0C3356")
IID_IGraphicsCaptureItem = GUID.of("79C3F95B-31F7-4EC2-A464-632EF5D30760")
IID_IDirect3D11CaptureFramePoolStatics2 = GUID.of("589B103F-6BBC-5DF5-A991-02E28B3B66D5")
IID_IGraphicsCaptureSession2 = GUID.of("2C39AE40-7D2E-5044-804E-8B6799D4CF9E")
IID_IGraphicsCaptureSession3 = GUID.of("F2CDD966-22AE-5EA1-9596-3A289344C3BE")
IID_IDirect3DDevice = GUID.of("A37624AB-8D5F-4650-9D3E-9EAE3D9BC670")
IID_IDirect3DDxgiInterfaceAccess = GUID.of("A9B3D012-3DF2-4EE3-B8D1-8695F457D3C1")
IID_IClosable = GUID.of("30D5A829-7FA4-4026-83BB-D75BAE4EA99E")
IID_IDXGIDevice = GUID.of("54EC77FA-1377-44E6-8C32-88FD5F44C84C")
IID_ID3D11Texture2D = GUID.of("6F15AAF2-D208-4E89-9AB4-489535D34F9C")

B8G8R8A8_UNORM = 87          # DirectXPixelFormat.B8G8R8A8UIntNormalized(= DXGI_FORMAT_B8G8R8A8_UNORM)
DWMWA_EXTENDED_FRAME_BOUNDS = 9

_combase = ctypes.WinDLL("combase")
_combase.WindowsCreateString.argtypes = [w.LPCWSTR, c_uint, POINTER(c_void_p)]
_combase.WindowsDeleteString.argtypes = [c_void_p]
_combase.RoGetActivationFactory.argtypes = [c_void_p, POINTER(GUID), POINTER(c_void_p)]
_combase.RoInitialize.argtypes = [c_uint]
_d3d11 = ctypes.WinDLL("d3d11")
_d3d11.CreateDirect3D11DeviceFromDXGIDevice.argtypes = [c_void_p, POINTER(c_void_p)]
_user32 = ctypes.WinDLL("user32")
_user32.IsWindow.argtypes = [w.HWND]
_user32.GetClientRect.argtypes = [w.HWND, POINTER(w.RECT)]
_user32.ClientToScreen.argtypes = [w.HWND, POINTER(w.POINT)]
_dwmapi = ctypes.WinDLL("dwmapi")
_dwmapi.DwmGetWindowAttribute.argtypes = [w.HWND, w.DWORD, c_void_p, w.DWORD]


def _vcall(obj, idx, *argtypes, restype=HRESULT):
    vtbl = ctypes.cast(c_void_p(obj), POINTER(POINTER(c_void_p)))[0]
    fn = WINFUNCTYPE(restype, c_void_p, *argtypes)(vtbl[idx])
    return lambda *a: fn(obj, *a)


def _check(hr, what):
    if hr < 0:
        raise OSError(f"{what} 실패: HRESULT 0x{hr & 0xFFFFFFFF:08X}")
    return hr


def _release(p):
    if p:
        try:
            _vcall(p, 2, restype=c_ulong)()
        except OSError:
            pass


def _qi(p, iid) -> int:
    out = c_void_p()
    _check(_vcall(p, 0, POINTER(GUID), POINTER(c_void_p))(byref(iid), byref(out)), "QueryInterface")
    return out.value


def _close(p):
    """IClosable.Close (WinRT 객체: 프레임·세션·프레임 풀)."""
    if not p:
        return
    try:
        c = _qi(p, IID_IClosable)
        try:
            _vcall(c, 6)()
        finally:
            _release(c)
    except OSError:
        pass


def _factory(class_name: str, iid: GUID) -> int:
    hs = c_void_p()
    _check(_combase.WindowsCreateString(class_name, len(class_name), byref(hs)), "WindowsCreateString")
    try:
        f = c_void_p()
        _check(_combase.RoGetActivationFactory(hs, byref(iid), byref(f)), f"RoGetActivationFactory({class_name})")
        return f.value
    finally:
        _combase.WindowsDeleteString(hs)


_ro_ready = False


def _ro_init():
    global _ro_ready
    if not _ro_ready:
        hr = _combase.RoInitialize(1)   # MTA. 이미 초기화(S_FALSE)나 다른 방식(RPC_E_CHANGED_MODE)이어도 그대로 씀
        _ro_ready = True
        return hr


def client_offset(hwnd) -> tuple[int, int, int, int] | None:
    """WGC 창 프레임 안에서 클라이언트 영역의 (x, y, w, h). 프레임 원점 = DWM 확장 테두리(보이는 창 테두리) 왼쪽 위."""
    rc = w.RECT()
    if not _user32.GetClientRect(hwnd, byref(rc)):
        return None
    pt = w.POINT(0, 0)
    _user32.ClientToScreen(hwnd, byref(pt))
    efb = w.RECT()
    if _dwmapi.DwmGetWindowAttribute(hwnd, DWMWA_EXTENDED_FRAME_BOUNDS, byref(efb), ctypes.sizeof(efb)) != 0:
        return (0, 0, rc.right, rc.bottom)
    return (pt.x - efb.left, pt.y - efb.top, rc.right, rc.bottom)


class WgcWindowCapture:
    """창 하나(HWND)의 내용만 캡처. grab(hwnd)는 그 창 클라이언트 영역 그림(RGB) 또는 None.

    - 프레임 풀은 free-threaded(디스패처 없이 TryGetNextFrame으로 꺼냄), 버퍼 2개.
    - 꺼낼 때 쌓인 프레임을 모두 비우고(가장 새 것 하나만 남김) 바로 다음 프레임을 잠깐(wait_ms) 기다려
      되도록 지금 화면을 씁니다(게임은 계속 그리므로 1프레임 안에 옴, 멈춘 창은 마지막 그림을 씀).
    - 노란 캡처 테두리·마우스 커서는 끕니다(IsBorderRequired=false, IsCursorCaptureEnabled=false).
    - DWM이 다시 시작되면 세션이 죽으므로 reset()으로 장치부터 다시 만듭니다(호출 쪽에서 DWM 재시작 감지)."""

    def __init__(self, wait_ms: int = 40, first_wait_ms: int = 400):
        _ro_init()
        self.wait_ms = wait_ms
        self.first_wait_ms = first_wait_ms
        self.border_off = None      # 테두리 끄기 성공 여부(진단)
        self.dev = c_void_p(); self.ctx = c_void_p(); self.rtdev = 0
        self.item = 0; self.pool = 0; self.session = 0; self.hwnd = None
        self.pool_size = (0, 0)
        self.stage = c_void_p(); self.stage_size = (0, 0)
        self.last: Image.Image | None = None
        self.frames = 0
        self._device()

    # --- 장치
    def _device(self):
        fl = c_uint()
        # D3D_DRIVER_TYPE_HARDWARE=1, D3D11_CREATE_DEVICE_BGRA_SUPPORT=0x20, D3D11_SDK_VERSION=7
        _check(ctypes.windll.d3d11.D3D11CreateDevice(None, 1, None, 0x20, None, 0, 7, byref(self.dev), byref(fl),
                                                     byref(self.ctx)), "D3D11CreateDevice")
        dxgi = _qi(self.dev.value, IID_IDXGIDevice)
        try:
            insp = c_void_p()
            _check(_d3d11.CreateDirect3D11DeviceFromDXGIDevice(dxgi, byref(insp)), "CreateDirect3D11DeviceFromDXGIDevice")
            try:
                self.rtdev = _qi(insp.value, IID_IDirect3DDevice)
            finally:
                _release(insp.value)
        finally:
            _release(dxgi)

    def _stop_session(self):
        for name in ("session", "pool"):
            p = getattr(self, name)
            if p:
                _close(p); _release(p)
                setattr(self, name, 0)
        if self.item:
            _release(self.item); self.item = 0
        self.hwnd = None; self.pool_size = (0, 0); self.last = None

    def close(self):
        self._stop_session()
        if self.stage.value:
            _release(self.stage.value); self.stage = c_void_p(); self.stage_size = (0, 0)
        if self.rtdev:
            _close(self.rtdev); _release(self.rtdev); self.rtdev = 0
        for name in ("ctx", "dev"):
            v = getattr(self, name)
            if v.value:
                _release(v.value); setattr(self, name, c_void_p())

    def reset(self):
        """DWM 재시작 등: 세션·장치를 모두 버리고 다시 만듦."""
        self.close()
        self._device()

    # --- 세션
    def _start(self, hwnd):
        self._stop_session()
        interop = _factory("Windows.Graphics.Capture.GraphicsCaptureItem", IID_IGraphicsCaptureItemInterop)
        try:
            item = c_void_p()
            _check(_vcall(interop, 3, w.HWND, POINTER(GUID), POINTER(c_void_p))(hwnd, byref(IID_IGraphicsCaptureItem),
                                                                                byref(item)), "CreateForWindow")
            self.item = item.value
        finally:
            _release(interop)
        sz = SizeInt32()
        _check(_vcall(self.item, 7, POINTER(SizeInt32))(byref(sz)), "GraphicsCaptureItem.Size")
        stat = _factory("Windows.Graphics.Capture.Direct3D11CaptureFramePool", IID_IDirect3D11CaptureFramePoolStatics2)
        try:
            pool = c_void_p()
            _check(_vcall(stat, 6, c_void_p, c_int32, c_int32, SizeInt32, POINTER(c_void_p))(
                self.rtdev, B8G8R8A8_UNORM, 2, sz, byref(pool)), "CreateFreeThreaded")
            self.pool = pool.value
        finally:
            _release(stat)
        self.pool_size = (sz.Width, sz.Height)
        ses = c_void_p()
        _check(_vcall(self.pool, 10, c_void_p, POINTER(c_void_p))(self.item, byref(ses)), "CreateCaptureSession")
        self.session = ses.value
        for iid, what in ((IID_IGraphicsCaptureSession2, "cursor"), (IID_IGraphicsCaptureSession3, "border")):
            try:
                s = _qi(self.session, iid)
            except OSError:
                if what == "border":
                    self.border_off = False
                continue
            try:
                hr = _vcall(s, 7, ctypes.c_bool)(False)
                if what == "border":
                    self.border_off = hr >= 0
            finally:
                _release(s)
        _check(_vcall(self.session, 6)(), "StartCapture")
        self.hwnd = hwnd
        self.frames = 0

    def _next(self) -> int:
        f = c_void_p()
        hr = _vcall(self.pool, 7, POINTER(c_void_p))(byref(f))
        _check(hr, "TryGetNextFrame")
        return f.value or 0

    def _copy(self, frame, crop) -> Image.Image | None:
        """프레임에서 crop(x, y, w, h: 프레임 좌표) 부분만 CPU로 복사."""
        cs = SizeInt32()
        _vcall(frame, 8, POINTER(SizeInt32))(byref(cs))
        if (cs.Width, cs.Height) != self.pool_size and cs.Width > 0 and cs.Height > 0:
            # 창 크기가 바뀜 → 다음 프레임부터 새 크기로(이번 프레임은 겹치는 부분만 씀)
            _vcall(self.pool, 6, c_void_p, c_int32, c_int32, SizeInt32)(self.rtdev, B8G8R8A8_UNORM, 2, cs)
            self.pool_size = (cs.Width, cs.Height)
        surf = c_void_p()
        _check(_vcall(frame, 6, POINTER(c_void_p))(byref(surf)), "Frame.Surface")
        try:
            acc = _qi(surf.value, IID_IDirect3DDxgiInterfaceAccess)
            try:
                tex = c_void_p()
                _check(_vcall(acc, 3, POINTER(GUID), POINTER(c_void_p))(byref(IID_ID3D11Texture2D), byref(tex)),
                       "GetInterface(ID3D11Texture2D)")
            finally:
                _release(acc)
        finally:
            _release(surf.value)
        try:
            desc = D3D11_TEXTURE2D_DESC()
            _vcall(tex.value, 10, POINTER(D3D11_TEXTURE2D_DESC), restype=None)(byref(desc))
            fw, fh = min(cs.Width, desc.Width), min(cs.Height, desc.Height)
            x, y, cw, ch = crop
            x0, y0 = max(0, x), max(0, y)
            x1, y1 = min(fw, x + cw), min(fh, y + ch)
            if x1 - x0 < 8 or y1 - y0 < 8:
                return None
            W, H = x1 - x0, y1 - y0
            if self.stage_size != (W, H) or not self.stage.value:
                if self.stage.value:
                    _release(self.stage.value); self.stage = c_void_p()
                sd = D3D11_TEXTURE2D_DESC(W, H, 1, 1, desc.Format, 1, 0, 3, 0, 0x20000, 0)   # STAGING, CPU READ
                _check(_vcall(self.dev.value, 5, POINTER(D3D11_TEXTURE2D_DESC), c_void_p, POINTER(c_void_p))(
                    byref(sd), None, byref(self.stage)), "CreateTexture2D(staging)")
                self.stage_size = (W, H)
            box = D3D11_BOX(x0, y0, 0, x1, y1, 1)
            # CopySubresourceRegion(dst, dstSub, dx, dy, dz, src, srcSub, box) = ID3D11DeviceContext vtable 46
            _vcall(self.ctx.value, 46, c_void_p, c_uint, c_uint, c_uint, c_uint, c_void_p, c_uint, POINTER(D3D11_BOX),
                   restype=None)(self.stage, 0, 0, 0, 0, tex, 0, byref(box))
            m = D3D11_MAPPED_SUBRESOURCE()
            _check(_vcall(self.ctx.value, 14, c_void_p, c_uint, c_uint, c_uint, POINTER(D3D11_MAPPED_SUBRESOURCE))(
                self.stage, 0, 1, 0, byref(m)), "Map")
            try:
                from capture import bgra_to_rgb          # OV14B: 복사·변환 한 번에(약 2배 빠름)
                img = bgra_to_rgb(m.pData, m.RowPitch, W, H)
            finally:
                _vcall(self.ctx.value, 15, c_void_p, c_uint, restype=None)(self.stage, 0)
            if (x0, y0) != (x, y) or (W, H) != (cw, ch):
                # 프레임이 클라이언트 영역보다 작음(창 크기 바뀌는 중) → 크기를 맞춰 빈 곳은 검게
                full = Image.new("RGB", (cw, ch))
                full.paste(img, (x0 - x, y0 - y))
                img = full
            return img
        finally:
            _release(tex.value)

    def grab(self, hwnd) -> Image.Image | None:
        """hwnd 창의 클라이언트 영역 그림(RGB). 아직 프레임이 없거나 실패하면 None."""
        if not hwnd or not _user32.IsWindow(hwnd):
            return None
        crop = client_offset(hwnd)
        if crop is None or crop[2] <= 0 or crop[3] <= 0:
            return None
        if hwnd != self.hwnd or not self.session:
            self._start(hwnd)
        newest = 0
        try:
            while True:                     # 쌓인 프레임 비우기(가장 새 것만 남김)
                f = self._next()
                if not f:
                    break
                if newest:
                    _close(newest); _release(newest)
                newest = f
            wait = self.first_wait_ms if (self.last is None and not newest) else self.wait_ms
            t_end = time.perf_counter() + wait / 1000.0
            while True:                     # 바로 다음 프레임을 잠깐 기다림(지금 화면)
                f = self._next()
                if f:
                    if newest:
                        _close(newest); _release(newest)
                    newest = f
                    break
                if time.perf_counter() >= t_end:
                    break
                time.sleep(0.002)
            if newest:
                img = self._copy(newest, crop)
                if img is not None:
                    self.last = img; self.frames += 1
            elif self.last is not None and self.last.size != (crop[2], crop[3]):
                return None                 # 창 크기가 바뀌었는데 새 프레임이 아직 없음
            return self.last
        finally:
            if newest:
                _close(newest); _release(newest)
