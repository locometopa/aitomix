@echo off
rem Sube los cambios a GitHub: muestra lo modificado, pide un mensaje, hace commit y push.
cd /d "%~dp0"
title AITOMIX - subir cambios
set "PY=.venv-build\Scripts\python.exe"
if not exist ".venv-build\Scripts\python.exe" set "PY=py -3.13"

echo ==^> Cambios pendientes
git status --short
echo.
set "MSG="
set /p "MSG=Mensaje del commit (vacio = cancelar; sin comillas ni &): "
if not defined MSG (
    echo Cancelado.
    pause
    exit /b 0
)

choice /c SN /m "Pasar los tests antes de subir"
if errorlevel 2 goto commit
%PY% tests\run_all.py
if errorlevel 1 (
    echo.
    echo *** HAY FALLOS: no se sube nada.
    pause
    exit /b 1
)

:commit
git add -A
git commit -m "%MSG%"
if errorlevel 1 (
    echo.
    echo *** No se pudo hacer el commit ^(revisa el mensaje de arriba^).
    pause
    exit /b 1
)

echo.
choice /c SN /m "Subir a GitHub (git push)"
if errorlevel 2 goto fin
git push
if errorlevel 1 (
    echo.
    echo *** El push ha fallado. Prueba antes: git pull
)

:fin
echo.
pause
