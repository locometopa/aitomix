@echo off
rem TODO EN UNO: pasa los tests y, si salen bien, hace commit y push solo. Doble clic y listo.
rem El mensaje del commit lo deja Claude en mensaje.txt (si no existe, pone la fecha).
cd /d "%~dp0"
setlocal EnableDelayedExpansion
title AITOMIX - listo
set "PY=.venv-build\Scripts\python.exe"
if not exist ".venv-build\Scripts\python.exe" set "PY=py -3.13"

echo ==^> 1/3 Tests automaticos
powershell -NoProfile -ExecutionPolicy Bypass -File installer\hay_verde.ps1
if not errorlevel 1 (
    echo Ya estaban en verde con estos mismos cambios: no se repiten.
) else (
    %PY% tests\run_all.py
    if errorlevel 1 (
        echo.
        echo *** HAY FALLOS: no se sube nada. Copia lo de arriba y pasaselo a Claude.
        pause
        exit /b 1
    )
)

echo.
echo ==^> 2/3 Commit
if not exist "mensaje.txt" echo Cambios %date% %time% > "mensaje.txt"
git add -A
git diff --cached --quiet
if not errorlevel 1 (
    rem Nada nuevo que preparar; pero puede haber commits sin subir (p. ej. los hizo Claude).
    set "AHEAD=0"
    for /f %%i in ('git rev-list --count @{u}..HEAD 2^>nul') do set "AHEAD=%%i"
    if "!AHEAD!"=="0" (
        echo Nada nuevo que subir: todo estaba ya en GitHub.
        del "mensaje.txt" 2>nul
        timeout /t 5 >nul
        exit /b 0
    )
    echo Nada nuevo que preparar, pero hay !AHEAD! commit^(s^) sin subir: los empujo.
    del "mensaje.txt" 2>nul
    goto push
)
git commit -F "mensaje.txt"
if errorlevel 1 (
    echo.
    echo *** El commit fallo ^(mira el mensaje de arriba^).
    pause
    exit /b 1
)

:push
echo.
echo ==^> 3/3 Subiendo a GitHub
git push
if errorlevel 1 (
    echo.
    echo *** El push fallo. Prueba antes: git pull
    pause
    exit /b 1
)

del "mensaje.txt" 2>nul
echo.
echo LISTO: tests OK y subido. Esta ventana se cierra sola.
timeout /t 5 >nul
