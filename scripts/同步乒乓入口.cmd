@echo off
chcp 65001 >nul
title MS01 同步 · 左侧栏加「乒乓」入口
setlocal enabledelayedexpansion
cd /d "%~dp0"
set "ROOT=%~dp0"
set "SRC=%ROOT%files\source\thview_station"
set "OUT=%ROOT%files\app\StationUI.exe"
set "CSC=%WINDIR%\Microsoft.NET\Framework64\v4.0.30319\csc.exe"
set "LOG=%ROOT%编译日志.txt"
set "NEW=%TEMP%\StationUI.pingpong.exe"
set "ALL=%TEMP%\ms01_pp_all.txt"
set "LIST=%TEMP%\ms01_pp_src.txt"
set "PY=%ROOT%files\runtime\python.exe"

echo ============================================================
echo   同步界面：左侧栏第 7 项加入「乒乓」
echo   点它 → 启动 pingpong\start_pingpong.cmd
echo ============================================================
echo.

echo   [1/4] 关闭正在运行的感知台 ...
taskkill /f /im "StationUI.exe" >nul 2>&1
taskkill /f /im "MS01.exe" >nul 2>&1
taskkill /f /im "ms01_live_capture.exe" >nul 2>&1
taskkill /f /im "ms01_capture_win.exe" >nul 2>&1
timeout /t 3 /nobreak >nul

echo   [2/4] 编译界面（10-30 秒，别关窗口）...
if exist "%ALL%" del "%ALL%"
if exist "%LIST%" del "%LIST%"
for %%F in ("%SRC%\*.cs") do echo "%%~fF">>"%ALL%"
findstr /v /i /c:"PortableLauncher.cs" /c:"StationLauncher.cs" "%ALL%" >"%LIST%"
if exist "%NEW%" del "%NEW%" >nul 2>&1
"%CSC%" /nologo /target:winexe /platform:x64 /reference:System.Windows.Forms.dll /reference:System.Drawing.dll /reference:System.Web.Extensions.dll /reference:System.Management.dll /win32manifest:"%SRC%\StationUI.manifest" /out:"%NEW%" @"%LIST%" >>"%LOG%" 2>&1
if not exist "%NEW%" goto compilefail

echo   [3/4] 替换主程序（失败自动重试 6 次）...
set "OK="
for /l %%I in (1,1,6) do (
    if not defined OK (
        copy /y "%NEW%" "%OUT%" >>"%LOG%" 2>&1
        if not errorlevel 1 (
            set "OK=1"
        ) else (
            echo         第 %%I 次失败，等 4 秒再试...
            timeout /t 4 /nobreak >nul
        )
    )
)
if not defined OK goto copyfail

echo   [4/4] 校验新程序 ...
if not exist "%PY%" goto verifyfail
"%PY%" -c "import sys;d=open(sys.argv[1],'rb').read().decode('utf-16-le','ignore');sys.exit(0 if ('乒乓' in d and 'start_pingpong.cmd' in d) else 1)" "%OUT%"
if errorlevel 1 goto verifyfail
>"%ROOT%files\app\.ui_built" echo built

echo.
echo ============================================================
echo   完成。左侧栏现在是：
echo     实时感知 / 回放 / 设备 / 标注 / 跑酷 / 体感射击 / 乒乓
echo   点「乒乓」会拉起 8770 骨骼服务并打开体感乒乓。
echo   首次进去先在「说明」里看动作对照表，然后标定一次。
echo   正在重新启动感知台 ...
echo ============================================================
timeout /t 3 /nobreak >nul
start "" "%ROOT%start.cmd"
exit /b 0

:compilefail
echo.
echo [失败] 编译没通过，原程序未改动。
echo        原因见 %LOG%
pause
exit /b 1

:copyfail
echo.
echo [失败] 新程序被占用，替换不了。
echo        请把感知台彻底关掉（任务管理器里确认没有 StationUI.exe）再跑一次。
pause
exit /b 1

:verifyfail
echo.
echo [失败] 新程序里没找到「乒乓」字样，说明源码没同步到位。
pause
exit /b 1
