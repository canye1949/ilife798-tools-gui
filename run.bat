@echo off
rem ILife798 launcher - double click to open the main menu.
rem ASCII only on purpose: Chinese text in a .bat breaks cmd parsing after chcp 65001.
chcp 65001 >nul
setlocal
set "PYTHONIOENCODING=utf-8"
set "PYTHONUTF8=1"
set "HERE=%~dp0"
set "TOOLS=%HERE%tools"

if not exist "%TOOLS%\ilife798_launch.py" set "TOOLS=%HERE%src"
if not exist "%TOOLS%\ilife798_launch.py" goto notools

set "PY=python.exe"
set "VENV=%HERE%..\..\tmp\pyside6-venv\Scripts"
if exist "%VENV%\python.exe" set "PY=%VENV%\python.exe"

where python >nul 2>nul
if errorlevel 1 if /i "%PY%"=="python.exe" goto nopython

cd /d "%TOOLS%"
"%PY%" ilife798_launch.py
echo.
pause
goto :eof

:notools
echo [ilife798] tools folder missing: %TOOLS%
echo [ilife798] Extract the whole zip, keep tools next to this file.
pause
exit /b 1

:nopython
echo [ilife798] Python not found in PATH.
echo [ilife798] Install Python 3.8+ and tick Add python.exe to PATH.
echo [ilife798] Or download ilife798-exe-win64.zip from the release page - no Python needed.
pause
exit /b 1
