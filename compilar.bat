@echo off
rem Genera el instalador (dist\installer). Pregunta antes la version nueva.
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File installer\compilar.ps1
pause
