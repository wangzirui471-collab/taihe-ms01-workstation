@echo off
chcp 65001 >nul
title MS01 恢复 · 关键点发布频率
setlocal
set "APP=%~dp0files\app"
set "CUR=%APP%\ms01_viewer_impl.pyc"
set "BAK=%APP%\ms01_viewer_impl.orig.pyc"

echo ============================================================
echo   把感知台的关键点发布频率改回原厂设置（12 次/秒）
echo   只在低延迟补丁导致异常时才用这个脚本。
echo ============================================================
echo.

if not exist "%BAK%" (
  echo [错误] 找不到备份 %BAK%
  echo        说明补丁没打上，或者备份被删了。
  pause
  exit /b 1
)

taskkill /f /im "StationUI.exe" >nul 2>&1
taskkill /f /im "MS01.exe" >nul 2>&1
timeout /t 2 /nobreak >nul

copy /y "%BAK%" "%CUR%" >nul 2>&1
if errorlevel 1 (
  echo [失败] 文件被占用，请确认感知台已完全退出后重试。
  pause
  exit /b 1
)

echo 已恢复。重新启动感知台 ...
timeout /t 1 /nobreak >nul
start "" "%~dp0start.cmd"
exit /b 0
