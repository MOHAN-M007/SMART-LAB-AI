@echo off
setlocal
title SmartLab AI Live Console

set "ROOT=%~dp0"
set "APP_DIR=%ROOT%new-proto"
set "PYTHON=%ROOT%.venv\Scripts\python.exe"

if not exist "%PYTHON%" (
    echo [ERROR] Python virtual environment not found:
    echo   "%PYTHON%"
    echo.
    pause
    exit /b 1
)

if not exist "%APP_DIR%\app.py" (
    echo [ERROR] app.py not found in:
    echo   "%APP_DIR%"
    echo.
    pause
    exit /b 1
)

cd /d "%APP_DIR%"

echo ==================================================
echo   SmartLab AI - Live Console
echo ==================================================
echo.
echo Local URL : http://localhost:5000
echo API Docs  : http://localhost:5000/docs
echo Agent EXE : http://localhost:5000/SmartLab-Agent.exe
echo Database  : %APP_DIR%\instance\smartlab.db
echo.
echo LAN addresses (use on other lab PCs):
for /f "tokens=2 delims=:" %%A in ('ipconfig ^| findstr /i "IPv4"') do (
    for /f "tokens=*" %%B in ("%%A") do echo   http://%%B:5000
)
echo.

netstat -ano | findstr ":5000 " | findstr "LISTENING" >nul 2>&1
if %errorlevel% equ 0 (
    echo [INFO] SmartLab AI is already running on port 5000.
    echo Opening http://localhost:5000 in your browser...
    start "" "http://localhost:5000"
    echo.
    pause
    exit /b 0
)

echo Starting server... Keep this window open while using SmartLab AI.
echo Press Ctrl+C to stop the server.
echo.

start "" /min cmd /c "timeout /t 4 /nobreak >nul & start http://localhost:5000"
"%PYTHON%" app.py

echo.
echo Server stopped (exit code %errorlevel%).
pause
