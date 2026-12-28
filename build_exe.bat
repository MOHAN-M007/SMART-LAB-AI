@echo off
setlocal
title SmartLab AI - Build Agent EXE

set "ROOT=%~dp0"
set "APP_DIR=%ROOT%new-proto"
set "OUT_DIR=%ROOT%OUTPUT-EXE"
set "BUILD_PY=%ROOT%.agent-build\Scripts\python.exe"

if not exist "%BUILD_PY%" (
    echo [ERROR] Build environment Python not found:
    echo   "%BUILD_PY%"
    pause
    exit /b 1
)

if not exist "%OUT_DIR%" mkdir "%OUT_DIR%"

cd /d "%APP_DIR%"
echo Building SmartLab-Agent.exe...
"%BUILD_PY%" -m PyInstaller --onefile --windowed --noupx --name SmartLab-Agent --distpath . --workpath "%ROOT%.agent-build\work" --specpath "%ROOT%.agent-build" --collect-submodules winrt.windows.networking.connectivity windows_agent.py
if %errorlevel% neq 0 (
    echo [ERROR] Build failed (exit code %errorlevel%).
    pause
    exit /b %errorlevel%
)

copy /y "%APP_DIR%\SmartLab-Agent.exe" "%OUT_DIR%\SmartLab-Agent.exe" >nul
echo.
echo Done! Saved to:
echo   %APP_DIR%\SmartLab-Agent.exe
echo   %OUT_DIR%\SmartLab-Agent.exe
pause

