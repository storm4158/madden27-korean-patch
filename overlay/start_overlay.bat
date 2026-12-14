@echo off
chcp 65001 >nul
cd /d "%~dp0"
title Madden Korean Overlay
rem 소스로 실행할 때 쓰는 파일입니다. 배포판은 MaddenKR_Overlay.exe를 바로 실행하세요.
rem 덧붙인 옵션은 그대로 넘깁니다. 예) start_overlay.bat --wait-game
if exist "MaddenKR_Overlay.exe" (
    "%~dp0MaddenKR_Overlay.exe" %*
    goto :end
)
if not exist ".venv\Scripts\python.exe" (
    echo [오류] .venv가 없습니다. 먼저 아래를 실행하세요.
    echo    python -m venv .venv
    echo    .venv\Scripts\pip install -r requirements.txt
    goto :end
)
echo 오버레이를 켭니다. 끝내기: Ctrl+Alt+Q 또는 이 창 닫기
"%~dp0.venv\Scripts\python.exe" "%~dp0live.py" %*
:end
pause
