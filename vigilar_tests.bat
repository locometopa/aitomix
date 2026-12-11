@echo off
rem Deja esta ventana abierta (minimizada): pasa los tests cada vez que se guardan cambios y deja el resultado en resultado.txt
cd /d "%~dp0"
title AITOMIX - vigilante de tests
powershell -NoProfile -ExecutionPolicy Bypass -File installer\vigilar_tests.ps1
pause
