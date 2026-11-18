@echo off
rem ILife798 启动器 —— 双击进主菜单
rem 便携版：使用本文件旁边的 tools\ 目录，不含任何绝对路径
chcp 65001 >nul
setlocal
set "PYTHONIOENCODING=utf-8"
set "HERE=%~dp0"
set "TOOLS=%HERE%tools"

where python >nul 2>nul
if errorlevel 1 (
  echo [ilife798] 没找到 python，请先安装 Python 3.8+ 并加入 PATH。
  pause
  exit /b 1
)

if not exist "%TOOLS%\ilife798_launch.py" (
  echo [ilife798] tools 目录不完整：%TOOLS%
  echo [ilife798] 请把压缩包里的 tools 目录和本文件放在一起。
  pause
  exit /b 1
)

cd /d "%TOOLS%"
python ilife798_launch.py
echo.
pause
