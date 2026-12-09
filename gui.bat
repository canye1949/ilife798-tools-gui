@echo off
rem ILife798 GUI launcher - PySide6.
rem ASCII only on purpose: Chinese text in a .bat breaks cmd parsing after chcp 65001.
rem Also: never put a bare ) inside an echo that lives in an if-block - it closes the block.
chcp 65001 >nul
setlocal
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
set "HERE=%~dp0"

set "TOOLS=%HERE%tools"
if not exist "%TOOLS%\ilife798_gui.py" set "TOOLS=%HERE%src"
if not exist "%TOOLS%\ilife798_gui.py" goto nogui

rem Prefer a local dev venv when present - repo layout: repo/../../tmp/pyside6-venv
set "PY=python.exe"
set "PYW=pythonw.exe"
set "VENV=%HERE%..\..\tmp\pyside6-venv\Scripts"
if not exist "%VENV%\python.exe" set "VENV=%HERE%.venv\Scripts"
if exist "%VENV%\python.exe" goto usevenv
goto findpath

:usevenv
set "PY=%VENV%\python.exe"
set "PYW=%VENV%\pythonw.exe"
goto checkdep

:findpath
where python >nul 2>nul
if errorlevel 1 goto nopython

:checkdep
"%PY%" -c "import PySide6" >nul 2>nul
if errorlevel 1 goto nodep

cd /d "%TOOLS%"
start "" "%PYW%" ilife798_gui.py %*
goto :eof

:nogui
echo [ilife798] ilife798_gui.py not found - extract the whole zip first.
pause
exit /b 2

:nopython
echo [ilife798] Python not found in PATH.
echo [ilife798] Install Python 3.8+ or download ilife798-exe-win64.zip from the release page.
pause
exit /b 2

:nodep
echo [ilife798] PySide6 is missing in this Python: %PY%
echo [ilife798] Fix: pip install -r requirements.txt
echo [ilife798] Or use the prebuilt ilife798-exe-win64.zip - no Python needed.
echo [ilife798] This build is GUI-only: there is no command-line menu to fall back to.
pause
exit /b 3
