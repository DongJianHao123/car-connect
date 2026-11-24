@echo off
rem Rebuild dist\CarConnect.exe (single-file). Requires: pip install flet pyinstaller pillow
cd /d "%~dp0"
python build_exe.py
if errorlevel 1 (
  echo BUILD FAILED
  pause
  exit /b 1
)
echo.
echo Build OK: dist\CarConnect.exe
pause
