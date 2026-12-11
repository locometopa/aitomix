@echo off
rem Mide arranque y cargas y deja el resultado en perf.txt (en esta carpeta). Doble clic y listo.
cd /d "%~dp0.."
title AITOMIX - medir
set "PY=.venv-build\Scripts\python.exe"
if not exist ".venv-build\Scripts\python.exe" set "PY=py -3.13"
del "%TEMP%\aitomix_perf.txt" 2>nul
set AITOMIX_PROFILE=1
echo Se va a abrir AITOMIX. Haz esto y luego CIERRA el programa:
echo   1. Cambia entre los menus un par de veces.
echo   2. Carga una cancion en cada plato (una que ya hayas cargado antes y una nueva).
echo   3. Ponlas a sonar unos segundos.
echo.
%PY% app\main.py
if exist "%TEMP%\aitomix_perf.txt" (
    copy /y "%TEMP%\aitomix_perf.txt" "perf.txt" >nul
    echo Medicion guardada en perf.txt: avisa a Claude y la lee.
) else (
    echo No se genero la medicion.
)
timeout /t 8 >nul
