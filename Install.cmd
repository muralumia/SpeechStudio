@echo off
setlocal DisableDelayedExpansion
chcp 65001 >nul
cd /d "%~dp0" || exit /b 1
for %%F in (.venv config.json models data tools) do if exist "%%F" goto existing
if defined STUDIO_CONFIG goto existing
set "VSWHERE=%ProgramFiles(x86)%\Microsoft Visual Studio\Installer\vswhere.exe"
if not exist "%VSWHERE%" goto buildtools
set "STUDIO_VS="
pushd "%ProgramFiles(x86)%\Microsoft Visual Studio\Installer" || goto buildtools
for /f "usebackq delims=" %%I in (`vswhere.exe -utf8 -latest -products * -version "[17.0,18.0)" -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath`) do set "STUDIO_VS=%%I"
popd
if not defined STUDIO_VS goto buildtools
call "%STUDIO_VS%\Common7\Tools\VsDevCmd.bat" -no_logo -arch=x64 -host_arch=x64
if errorlevel 1 goto buildtools
cd /d "%~dp0" || exit /b 1
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoLogo -NoProfile -ExecutionPolicy RemoteSigned -File ".\Install.ps1"
if errorlevel 1 goto failed
call ".\AddMenu.cmd"
exit /b %errorlevel%
:existing
echo Найдена существующая установка или STUDIO_CONFIG. Установка отменена, файлы сохранены.
echo Для готовой папки 1.7.0 откройте AddMenu.cmd. Для новой установки распакуйте ZIP в пустую папку.
goto failed
:buildtools
echo Нужны Visual Studio 2022 Build Tools с компонентами C++ x64 и Windows SDK.
:failed
echo Проверьте требования в docs\1.7.0.md, затем повторите установку в пустой папке.
pause
exit /b 1
