@echo off
rem ilife798tools-actions-manager：双击进图形界面（账号管理 + Actions 管理，不含本地跑批）
rem 只想要命令行菜单就双击 menu.bat；没有装 PySide6 时这个脚本会提示装依赖。
setlocal
chcp 65001 >nul
set PYTHONUTF8=1
cd /d "%~dp0"
if exist "%~dp0tools\ilife798_gui.py" cd /d "%~dp0tools"
if exist "%~dp0src\ilife798_gui.py" cd /d "%~dp0src"

where python >nul 2>nul
if errorlevel 1 (
  echo [ilife798tools-actions-manager] 没找到 python，请先装 Python 3.8+ 并勾选 Add to PATH
  pause
  exit /b 1
)

python ilife798_gui.py %*
if errorlevel 1 pause
endlocal
