@echo off
chcp 936 >nul
title MS01 界面同步 - 加入 COCO 17 点模型
setlocal enabledelayedexpansion
cd /d "%~dp0"
set "ROOT=%~dp0"
set "SRC=%ROOT%files\source\thview_station"
set "OUT=%ROOT%files\app\StationUI.exe"
set "CSC=%WINDIR%\Microsoft.NET\Framework64\v4.0.30319\csc.exe"
set "LOG=%ROOT%重编日志.txt"
set "NEW=%TEMP%\StationUI.coco.exe"
set "ALL=%TEMP%\ms01_coco_all.txt"
set "LIST=%TEMP%\ms01_coco_src.txt"

echo ============================================================
echo   1/4  关闭正在运行的上位机
echo ============================================================
taskkill /f /im "StationUI.exe" >nul 2>&1
taskkill /f /im "MS01.exe" >nul 2>&1
taskkill /f /im "ms01_live_capture.exe" >nul 2>&1
taskkill /f /im "ms01_capture_win.exe" >nul 2>&1
timeout /t 3 /nobreak >nul

echo.
echo   2/4  编译界面（约 10-30 秒，请稍等）
if exist "%ALL%" del "%ALL%"
if exist "%LIST%" del "%LIST%"
for %%F in ("%SRC%\*.cs") do echo "%%~fF">>"%ALL%"
findstr /v /i /c:"PortableLauncher.cs" /c:"StationLauncher.cs" "%ALL%" >"%LIST%"
if exist "%NEW%" del "%NEW%" >nul 2>&1
"%CSC%" /nologo /target:winexe /platform:x64 /reference:System.Windows.Forms.dll /reference:System.Drawing.dll /reference:System.Web.Extensions.dll /reference:System.Management.dll /win32manifest:"%SRC%\StationUI.manifest" /out:"%NEW%" @"%LIST%" >"%LOG%" 2>&1
if not exist "%NEW%" goto compilefail

echo.
echo   3/4  替换界面文件（最多重试 6 次）
set "OK="
for /l %%I in (1,1,6) do (
    if not defined OK (
        copy /y "%NEW%" "%OUT%" >>"%LOG%" 2>&1
        if not errorlevel 1 (
            set "OK=1"
        ) else (
            echo        第 %%I 次失败，等 4 秒重试...
            timeout /t 4 /nobreak >nul
        )
    )
)
if not defined OK goto copyfail

echo.
echo   4/4  校验并写入默认模型
"%ROOT%files\runtime\python.exe" -c "import sys;d=open(sys.argv[1],'rb').read().decode('utf-16-le','ignore');sys.exit(0 if 'yolo_coco' in d else 1)" "%OUT%"
if errorlevel 1 goto verifyfail
>"%ROOT%files\app\.ui_built" echo built
>"%ROOT%files\config\body_model.txt" echo yolo_coco
echo.
echo ============================================================
echo   完成：界面已含三个模型，默认选中 COCO 17 点
echo   正在启动上位机...
echo ============================================================
timeout /t 2 /nobreak >nul
start "" "%ROOT%start.cmd"
exit /b 0

:compilefail
echo.
echo [失败] 编译没通过，原界面文件未改动。
echo        请看 %LOG%
pause
exit /b 1

:copyfail
echo.
echo [失败] 界面文件被占用，替换失败。
echo        请把上位机窗口全部关掉（任务管理器里不能有 StationUI.exe），再运行一次。
pause
exit /b 1

:verifyfail
echo.
echo [失败] 新界面里没找到 COCO 选项，源码可能不是最新的。
pause
exit /b 1
