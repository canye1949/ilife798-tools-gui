@echo off
chcp 65001 >nul
cd /d "%~dp0"
git config core.hooksPath .githooks
if errorlevel 1 (
  echo 设置失败：确认当前目录是 git 仓库
  pause
  exit /b 1
)
echo.
echo 已启用 .githooks：
echo   post-commit 会自动把账号快照同步到 Actions
echo   日志：.git\ilife798-sync.log
echo   想连代码一起 push 到远端：set ILIFE798_HOOK_GIT_PUSH=1
pause
