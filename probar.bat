@echo off
rem Pasa los tests y, si quieres, abre la app midiendo tiempos. Doble clic y listo.
cd /d "%~dp0"
title AITOMIX - pruebas
set "PY=.venv-build\Scripts\python.exe"
if not exist ".venv-build\Scripts\python.exe" set "PY=py -3.13"

echo ==^> Tests automaticos (tardan un rato; abren la tarjeta de sonido en silencio)
%PY% tests\run_all.py
if errorlevel 1 (
    echo.
    echo *** HAY FALLOS: no subas esta version. Copia lo que sale arriba y pasamelo.
    pause
    exit /b 1
)
echo.
echo Todos los tests OK.
echo.
choice /c SN /m "Abrir la app con medicion de tiempos para revisar arranque y fluidez"
if errorlevel 2 goto fin

del "%TEMP%\aitomix_perf.txt" 2>nul
set AITOMIX_PROFILE=1
echo Abriendo la app: cambia de menu, carga dos canciones, ponlas a sonar y cierra la app.
%PY% app\main.py
echo.
echo ==^> Tiempos (%TEMP%\aitomix_perf.txt)
if exist "%TEMP%\aitomix_perf.txt" (type "%TEMP%\aitomix_perf.txt") else (echo No se genero el archivo.)

:fin
echo.
pause
