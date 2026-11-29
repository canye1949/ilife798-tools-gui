@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

rem 更新本机 exe：默认取最新 release 的 exe，部署到 C:\ilife798\exe\ILife798 并自检
rem   update-exe.bat            取最新 release
rem   update-exe.bat --build    用本地源码重新打包
rem   update-exe.bat --dry-run  只看会做什么

where python >nul 2>nul
if errorlevel 1 (
  echo [ilife798] 没找到 python。
  pause
  exit /b 2
)

python src\ilife798_exe.py %*
set code=%errorlevel%
echo.
if "%1"=="" pause
exit /b %code%
