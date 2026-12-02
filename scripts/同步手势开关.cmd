@echo off
chcp 936 >nul
title MS01 界面同步 - 新增「不启用手势」
setlocal enabledelayedexpansion
cd /d "%~dp0"
set "ROOT=%~dp0"
set "SRC=%ROOT%files\source\thview_station"
set "OUT=%ROOT%files\app\StationUI.exe"
set "CSC=%WINDIR%\Microsoft.NET\Framework64\v4.0.30319\csc.exe"
set "LOG=%ROOT%重编日志.txt"
set "NEW=%TEMP%\StationUI.handoff.exe"
set "ALL=%TEMP%\ms01_hand_all.txt"
set "LIST=%TEMP%\ms01_hand_src.txt"

echo ============================================================
echo   同步界面：手部模型增加「不启用手势」
echo   四项人体模型与 RTMPose 手部全部保留，只多一个档位
echo ============================================================
echo.
echo   [1/4] 关闭正在运行的上位机
taskkill /f /im "StationUI.exe" >nul 2>&1
taskkill /f /im "MS01.exe" >nul 2>&1
taskkill /f /im "ms01_live_capture.exe" >nul 2>&1
taskkill /f /im "ms01_capture_win.exe" >nul 2>&1
timeout /t 3 /nobreak >nul

echo   [2/4] 编译界面（10-30 秒，请稍等）
if exist "%ALL%" del "%ALL%"
if exist "%LIST%" del "%LIST%"
for %%F in ("%SRC%\*.cs") do echo "%%~fF">>"%ALL%"
findstr /v /i /c:"PortableLauncher.cs" /c:"StationLauncher.cs" "%ALL%" >"%LIST%"
if exist "%NEW%" del "%NEW%" >nul 2>&1
"%CSC%" /nologo /target:winexe /platform:x64 /reference:System.Windows.Forms.dll /reference:System.Drawing.dll /reference:System.Web.Extensions.dll /reference:System.Management.dll /win32manifest:"%SRC%\StationUI.manifest" /out:"%NEW%" @"%LIST%" >>"%LOG%" 2>&1
if not exist "%NEW%" goto compilefail

echo   [3/4] 替换界面文件（最多重试 6 次）
set "OK="
for /l %%I in (1,1,6) do (
    if not defined OK (
        copy /y "%NEW%" "%OUT%" >>"%LOG%" 2>&1
        if not errorlevel 1 (
            set "OK=1"
        ) else (
            echo         第 %%I 次失败，等 4 秒重试...
            timeout /t 4 /nobreak >nul
        )
    )
)
if not defined OK goto copyfail

echo   [4/4] 校验新界面
"%ROOT%files\runtime\python.exe" -c "import sys;d=open(sys.argv[1],'rb').read().decode('utf-16-le','ignore');sys.exit(0 if 'no-hands' in d else 1)" "%OUT%"
if errorlevel 1 goto verifyfail
>"%ROOT%files\app\.ui_built" echo built

echo.
echo ============================================================
echo   完成：手部模型下拉框现在有两项
echo     1. RTMPose 手部 21 点 ONNX（原有，默认）
echo     2. 不启用手势（只显示人体骨架，最省算力）
echo.
echo   选第 2 项后，采集端会收到 --no-hands，整段跳过手部。
echo   选择记进 files\config\hand_model.txt，下次启动沿用。
echo   正在启动上位机...
echo ============================================================
timeout /t 2 /nobreak >nul
start "" "%ROOT%start.cmd"
exit /b 0

:compilefail
echo.
echo [失败] 编译没通过，原界面文件未改动。
echo        原因见 %LOG%
pause
exit /b 1

:copyfail
echo.
echo [失败] 界面文件被占用，替换失败。
echo        把上位机窗口全部关掉（任务管理器里不能有 StationUI.exe），再运行一次。
pause
exit /b 1

:verifyfail
echo.
echo [失败] 新界面里没找到 no-hands 开关，源码可能没同步。
pause
exit /b 1
