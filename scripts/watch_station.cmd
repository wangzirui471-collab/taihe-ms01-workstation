@echo off
setlocal
set "DIR=%~dp0"
set /a n=0

:wait
tasklist /fi "imagename eq MS01.exe" /nh 2>nul | findstr /i "MS01.exe" >nul
if not errorlevel 1 goto running
set /a n+=1
if %n% geq 10 goto cleanup
timeout /t 2 /nobreak >nul
goto wait

:running
timeout /t 2 /nobreak >nul
tasklist /fi "imagename eq MS01.exe" /nh 2>nul | findstr /i "MS01.exe" >nul
if not errorlevel 1 goto running

:cleanup
timeout /t 1 /nobreak >nul
powershell -NoProfile -ExecutionPolicy Bypass -File "%DIR%cleanup_station.ps1"
exit /b 0
