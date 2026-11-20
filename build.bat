@echo off
rem 本地打包：生成 dist\ILife798\ILife798.exe（需要先装 requirements-dev.txt）
chcp 65001 >nul
setlocal
cd /d "%~dp0"

where python >nul 2>nul
if errorlevel 1 (
  echo [ilife798] 没找到 python。
  pause
  exit /b 2
)

python -c "import PyInstaller" >nul 2>nul
if errorlevel 1 (
  echo [ilife798] 先装打包依赖：pip install -r requirements-dev.txt
  pause
  exit /b 3
)

echo [ilife798] 开始打包…
python -m PyInstaller --clean --noconfirm ilife798_gui.spec
if errorlevel 1 (
  echo [ilife798] 打包失败，看上面日志。
  pause
  exit /b 1
)

echo.
echo [ilife798] 完成：dist\ILife798\ILife798.exe
pause
