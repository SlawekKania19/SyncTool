@echo off
setlocal
cd /d "%~dp0"

py -3 -m pip install -r requirements-build.txt
if errorlevel 1 exit /b 1

py -3 -m PyInstaller --clean --noconfirm --onefile --windowed --name SyncTool app.py
if errorlevel 1 exit /b 1

echo.
echo Gotowy plik: dist\SyncTool.exe
