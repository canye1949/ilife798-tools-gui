@echo off
rem ILife798 图形界面启动器（PySide6）
rem 需要先装依赖：pip install -r requirements.txt
chcp 65001 >nul
setlocal
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
set "HERE=%~dp0"

set "TOOLS=%HERE%tools"
if not exist "%TOOLS%\ilife798_gui.py" set "TOOLS=%HERE%src"
if not exist "%TOOLS%\ilife798_gui.py" (
  echo [ilife798] 找不到 ilife798_gui.py，请把压缩包完整解压。
  pause
  exit /b 2
)

where python >nul 2>nul
if errorlevel 1 (
  echo [ilife798] 没找到 python，请先安装 Python 3.8+ 并加入 PATH。
  pause
  exit /b 2
)

python -c "import PySide6" >nul 2>nul
if errorlevel 1 (
  echo [ilife798] 还没装界面依赖，先执行：
  echo            pip install -r requirements.txt
  echo [ilife798] 不装也能用：run.bat（命令行菜单，零依赖）
  pause
  exit /b 3
)

cd /d "%TOOLS%"
start "" pythonw ilife798_gui.py
