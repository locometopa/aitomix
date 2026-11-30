@echo off
rem Runs AITOMIX from source (development). The installed version uses AITOMIX.exe.
cd /d "%~dp0"
rem Prefer the build venv (Python 3.13 with every dependency); the global "python" may be 3.15, which lacks them.
if exist ".venv-build\Scripts\pythonw.exe" (
    start "" ".venv-build\Scripts\pythonw.exe" app\main.py
) else (
    start "" pythonw app\main.py
)
