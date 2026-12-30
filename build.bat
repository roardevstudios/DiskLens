@echo off
setlocal
cd /d "%~dp0"

where cargo >nul 2>nul
if errorlevel 1 (
    echo Rust and Cargo were not found on PATH.
    echo Install the stable toolchain from https://rustup.rs/ and retry.
    exit /b 1
)

echo Building DiskLens for Windows...
cargo build --release
if errorlevel 1 (
    echo Build failed.
    exit /b 1
)

echo.
echo Done. Executable: %~dp0target\release\disklens.exe
endlocal
