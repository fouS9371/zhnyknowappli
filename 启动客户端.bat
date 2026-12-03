@echo off
cd /d "%~dp0"
start "" pythonw -m app
if errorlevel 1 python -m app
