@echo off
cd /d "%~dp0"
where python >nul 2>nul && (python oppdater.py) || ("C:\Program Files\Python312\python.exe" oppdater.py)
if errorlevel 1 pause
start "" "site\index.html"
