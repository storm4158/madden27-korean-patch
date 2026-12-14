@echo off
rem Build the MaddenKR release folder (details: top of build_release.py)
rem   build_release.bat              full build: exe + out\MaddenKR_0.1.0_26919752.krp + zip
rem   build_release.bat --krp-only   keep the exe, put the new .krp in and re-make the zip
chcp 65001 >nul
"%~dp0.venv_build\Scripts\python.exe" "%~dp0build_release.py" %*
exit /b %errorlevel%
