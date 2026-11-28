@echo off
rem Deja esta ventana abierta: cada vez que guardes cambios genera el instalador en dist\installer.
cd /d "%~dp0"
title AITOMIX - compilacion automatica
powershell -NoProfile -ExecutionPolicy Bypass -File installer\vigilar.ps1
pause
