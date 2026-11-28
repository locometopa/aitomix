@echo off
rem Runs AITOMIX from source (development). The installed version uses AITOMIX.exe.
cd /d "%~dp0"
start "" pythonw app\main.py
