@echo off
rem ILife798 batch console - double click to jump straight into the interactive menu.
rem ASCII only on purpose: Chinese text in a .bat breaks cmd parsing after chcp 65001.
chcp 65001 >nul
setlocal
set "PYTHONIOENCODING=utf-8"
set "PYTHONUTF8=1"
set "HERE=%~dp0"
set "TOOLS=%HERE%tools"

if not exist "%TOOLS%\ilife798_menu.py" set "TOOLS=%HERE%src"
if not exist "%TOOLS%\ilife798_menu.py" goto notools

set "PY=python.exe"
set "VENV=%HERE%..\..\tmp\pyside6-venv\Scripts"
if exist "%VENV%\python.exe" set "PY=%VENV%\python.exe"

where python >nul 2>nul
if errorlevel 1 if /i "%PY%"=="python.exe" goto nopython

cd /d "%TOOLS%"
"%PY%" ilife798_menu.py
echo.
pause
goto :eof

:notools
echo [ilife798] tools folder missing: %TOOLS%
pause
exit /b 1

:nopython
echo [ilife798] Python not found in PATH.
pause
exit /b 1
