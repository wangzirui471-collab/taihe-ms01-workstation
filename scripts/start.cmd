@echo off
chcp 936 >nul
title MS01 IR Station
cd /d "%~dp0"

rem ---- clean stale instance / single instance guard ----
set "RUNNING="
for /f "delims=" %%P in ('tasklist /fi "imagename eq StationUI.exe" /nh 2^>nul ^| findstr /i "StationUI.exe"') do set "RUNNING=1"
if defined RUNNING (
    powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0check_running.ps1"
    if errorlevel 1 (
        echo Stale station process found, cleaning up ...
        call :cleanup
    ) else (
        echo.
        echo Station is already running. Not starting a second copy.
        timeout /t 3 /nobreak >nul
        exit /b 0
    )
)

if not exist "MS01.exe" (
    echo [ERROR] MS01.exe not found in this folder.
    pause
    exit /b 1
)
if not exist "files\runtime\python.exe" (
    echo [ERROR] files\runtime\python.exe is missing.
    pause
    exit /b 1
)
if not exist "gpu-deps\onnxruntime" (
    echo [WARN] gpu-deps incomplete: pose/hand models may refuse to run.
    echo.
)

set "MS01_GPU_DEPS=%CD%\gpu-deps"

if not exist "files\app\.ui_built" (
    echo.
    echo [WARN] UI not built yet. If the left menu lacks PARKOUR / FPS,
    echo        run the rebuild script once, then start again.
    echo.
    timeout /t 5 >nul
)

echo ============================================================
echo   MS01 IR Station
echo   dir : %CD%
echo   deps: %MS01_GPU_DEPS%
echo   first load takes 20-40s, do not double click
echo ============================================================
echo.

rem watchdog: cleans engine + UI after this window closes
start "MS01-Cleanup" /min cmd /c "%~dp0watch_station.cmd"

MS01.exe
set "RC=%ERRORLEVEL%"

call :cleanup

echo.
echo ------------------------------------------------------------
if "%RC%"=="0" goto :ok
echo Start failed, exit code: %RC%
echo.
for /f "delims=" %%f in ('dir /b /o-d "files\outputs\launcher_logs\*.log" 2^>nul') do (
    echo   ------ %%f ------
    type "files\outputs\launcher_logs\%%f"
    goto :tail
)
:ok
:tail
echo ------------------------------------------------------------
if "%RC%"=="0" exit /b 0
pause
exit /b 0

:cleanup
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0cleanup_station.ps1"
timeout /t 1 /nobreak >nul
exit /b 0
