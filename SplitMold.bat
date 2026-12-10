@echo off
rem Start SplitMold from this folder's own virtual environment.
cd /d "%~dp0"
".venv\Scripts\python.exe" -m splitmold %*
if errorlevel 1 pause
