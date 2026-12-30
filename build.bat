@echo off
setlocal
cd /d "%~dp0"
echo === DiskLens build ===

where python >nul 2>nul
if errorlevel 1 (
    echo Python 3.11+ was not found on PATH. Install it from python.org and retry.
    pause
    exit /b 1
)

python --version

echo Installing requirements...
python -m pip install --upgrade -r requirements.txt
if errorlevel 1 (
    echo Failed to install requirements.
    pause
    exit /b 1
)

echo Building DiskLens.exe ...
python -m PyInstaller --noconsole --onefile --name DiskLens --hidden-import scan_core --hidden-import psutil --clean --noconfirm main.py
if errorlevel 1 (
    echo Build failed.
    pause
    exit /b 1
)

echo.
echo Done. Executable: %~dp0dist\DiskLens.exe
pause
endlocal
