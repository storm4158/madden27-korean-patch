# -*- mode: python ; coding: utf-8 -*-
# 매든 한글 오버레이 v0.2 배포용 exe (onedir, 콘솔 없음). 소스: overlay\src
# 빌드: python build.py   (이 폴더에서)
import os

HERE = os.path.dirname(os.path.abspath(SPEC))
SRC = os.path.join(HERE, "src")

a = Analysis(
    [os.path.join(SRC, "live.py")],
    pathex=[SRC],
    binaries=[],
    datas=[],                      # 설정·사전은 exe 옆에 따로 둠: build.py가 복사
    hiddenimports=["offline_render", "wgc_capture"],   # 함수 안에서 import
    hookspath=[],
    runtime_hooks=[],
    excludes=["tkinter", "_tkinter", "PIL.ImageTk", "PIL.ImageQt", "numpy", "setuptools", "pkg_resources",
              "unittest", "pydoc", "test", "lib2to3", "xmlrpc",
              # 네트워크·안 쓰는 그림 형식 빼기(오버레이는 인터넷을 쓰지 않음, 그림은 PNG/JPG만)
              "ssl", "_ssl", "http", "urllib.request", "email", "PIL.AvifImagePlugin", "PIL._avif"],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="MaddenKR_Overlay",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,                 # 콘솔 창 없음(상태·오류는 %LOCALAPPDATA%\MaddenKR\overlay\overlay.log, 트레이 아이콘)
    disable_windowed_traceback=False,
    version=os.path.join(HERE, "version_info.txt"),
    icon=os.path.join(HERE, "..", "assets", "MaddenKR.ico"),   # OV16: 프로그램 아이콘(트레이 아이콘도 exe에서 이것을 꺼내 씀)
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="MaddenKR_Overlay",
)
