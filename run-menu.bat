@echo off
rem ILife798 batch console - double click to jump straight into the menu
rem Portable: uses the tools\ folder next to this file, no absolute paths.
chcp 65001 >nul
set PYTHONIOENCODING=utf-8
set "HERE=%~dp0"
set "TOOLS=%HERE%tools"

where python >nul 2>nul
if errorlevel 1 (
  echo [ilife798] python not found in PATH. Install Python 3.8+ and add it to PATH.
  pause
  exit /b 1
)

if not exist "%TOOLS%\ilife798_menu.py" (
  echo [ilife798] tools folder missing: %TOOLS%
  pause
  exit /b 1
)

cd /d "%TOOLS%"
python ilife798_menu.py
echo.
pause
