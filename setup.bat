@echo off
rem ILife798 environment check / auto-repair - double click this first.
rem ASCII only on purpose: Chinese text in a .bat breaks cmd parsing after chcp 65001.
chcp 65001 >nul
setlocal
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
set "HERE=%~dp0"
set "TOOLS=%HERE%tools"

if not exist "%TOOLS%\ilife798_env.py" set "TOOLS=%HERE%src"
if not exist "%TOOLS%\ilife798_env.py" goto notools

set "PY=python.exe"
set "VENV=%HERE%..\..\tmp\pyside6-venv\Scripts"
if exist "%VENV%\python.exe" set "PY=%VENV%\python.exe"

where python >nul 2>nul
if errorlevel 1 if /i "%PY%"=="python.exe" goto nopython

cd /d "%TOOLS%"
"%PY%" ilife798_env.py %*
set "RC=%ERRORLEVEL%"
echo.
if "%RC%"=="2" goto blocked
if "%RC%"=="1" goto fixed
echo [ilife798] Environment looks fine. Next: double click gui.bat
pause
goto :eof

:blocked
echo [ilife798] Hard requirement failed - see the messages above, then run this again.
pause
exit /b 2

:fixed
echo [ilife798] Environment repaired. Run this file once more to confirm everything is OK.
pause
goto :eof

:notools
echo [ilife798] ilife798_env.py not found - extract the whole zip first.
pause
exit /b 2

:nopython
echo [ilife798] Python not found in PATH.
echo [ilife798] Install Python 3.8+ and tick Add python.exe to PATH.
pause
exit /b 2
