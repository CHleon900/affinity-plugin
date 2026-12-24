@echo off
chcp 65001 >nul
setlocal
echo Affinity Plugin - installing...
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0install.ps1" %*
echo.
pause