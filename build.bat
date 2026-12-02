@echo off
setlocal
cd /d "%~dp0"

echo [Lumen Browser] Checking Python and PyInstaller...
python --version >nul 2>&1
if errorlevel 1 (
    echo ERROR: Python is not on PATH.
    exit /b 1
)

python -c "import webview, clr, PyInstaller" >nul 2>&1
if errorlevel 1 (
    echo Installing requirements...
    python -m pip install -r requirements.txt
    if errorlevel 1 exit /b 1
)

echo [Lumen Browser] Building standalone LumenBrowser.exe...
if exist build rmdir /s /q build
if exist dist\LumenBrowser.exe del /f /q dist\LumenBrowser.exe

python -m PyInstaller --noconfirm --clean LumenBrowser.spec
if errorlevel 1 (
    echo BUILD FAILED.
    exit /b 1
)

echo.
echo [Lumen Browser] Build complete: %~dp0dist\LumenBrowser.exe
endlocal
