@echo off
setlocal DisableDelayedExpansion
chcp 65001 >nul
cd /d "%~dp0" || exit /b 1
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoLogo -NoProfile -ExecutionPolicy RemoteSigned -File ".\AddMenu.ps1"
if errorlevel 1 (
  echo Не удалось создать ярлыки. Проверьте, что архив разблокирован и распакован целиком. См. docs\1.7.0.md.
  pause
  exit /b 1
)
pause
exit /b 0
