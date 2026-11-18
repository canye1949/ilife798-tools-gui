@echo off
rem ILife798 环境自检 / 自动补全 —— 第一次用先双击这个
rem 检查 Python 版本、标准库、脚本完整性、数据目录、账号文件、网关连通性；
rem 能自动补的直接补掉（建目录、建空账号文件、生成 env.bat、留检查报告）。
chcp 65001 >nul
setlocal
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
set "HERE=%~dp0"

set "TOOLS=%HERE%tools"
if not exist "%TOOLS%\ilife798_env.py" set "TOOLS=%HERE%src"
if not exist "%TOOLS%\ilife798_env.py" (
  echo [ilife798] 找不到 ilife798_env.py，请把压缩包完整解压后再试。
  pause
  exit /b 2
)

where python >nul 2>nul
if errorlevel 1 (
  echo [ilife798] 没找到 python，请先安装 Python 3.8+ 并勾选 Add python.exe to PATH。
  echo [ilife798] 下载地址：https://www.python.org/downloads/
  pause
  exit /b 2
)

cd /d "%TOOLS%"
python ilife798_env.py
set "RC=%ERRORLEVEL%"
echo.
if "%RC%"=="2" (
  echo [ilife798] 有硬性条件不满足，按上面的「怎么办」处理后重新双击本文件。
) else if "%RC%"=="1" (
  echo [ilife798] 环境已自动补全，建议再双击一次确认各项都是 OK。
) else (
  echo [ilife798] 环境没问题。回到上级目录双击 run.bat 进菜单。
)
echo.
pause
