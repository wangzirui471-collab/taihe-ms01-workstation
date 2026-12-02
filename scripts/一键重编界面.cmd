@echo off
chcp 936 >nul
title 重新编译 StationUI
setlocal
set "SILENT="
if /i "%~1"=="/silent" set "SILENT=1"
set "ROOT=%~dp0"
set "SRC=%ROOT%files\source\thview_station"
set "OUT=%ROOT%files\app\StationUI.exe"
set "CSC=%WINDIR%\Microsoft.NET\Framework64\v4.0.30319\csc.exe"
set "LOG=%ROOT%重编日志.txt"
set "NEW=%TEMP%\StationUI.new.exe"
set "ALL=%TEMP%\ms01_ui_all.txt"
set "LIST=%TEMP%\ms01_ui_sources.txt"

if exist "%LOG%" del "%LOG%" >nul 2>&1

if not exist "%CSC%" (
    echo [错误] 找不到 .NET 编译器：%CSC%
    echo        请先安装 .NET Framework 4.x（Win10/Win11 自带）。
    if not defined SILENT pause
    exit /b 1
)
if not exist "%SRC%\StationShell.cs" (
    echo [错误] 找不到源码目录：%SRC%
    if not defined SILENT pause
    exit /b 1
)
if not exist "%ROOT%files\app\StationUI.exe" (
    echo [错误] 找不到 %ROOT%files\app\StationUI.exe
    if not defined SILENT pause
    exit /b 1
)

rem 正在运行的上位机锁住 StationUI.exe，替换会失败。先关掉再编译。
set "RUNNING="
for /f "delims=" %%P in ('tasklist /fi "imagename eq StationUI.exe" /nh 2^>nul ^| findstr /i "StationUI.exe"') do set "RUNNING=1"
if defined RUNNING (
    echo [提示] 检测到上位机还在运行，先关闭它以替换 StationUI.exe ...
    taskkill /f /im "StationUI.exe" >nul 2>&1
    taskkill /f /im "MS01.exe" >nul 2>&1
    taskkill /f /im "ms01_live_capture.exe" >nul 2>&1
    taskkill /f /im "ms01_capture_win.exe" >nul 2>&1
    timeout /t 3 /nobreak >nul
)

echo 正在编译，约 10-30 秒...
if exist "%ALL%" del "%ALL%"
if exist "%LIST%" del "%LIST%"
for %%F in ("%SRC%\*.cs") do echo "%%~fF">>"%ALL%"
findstr /v /i /c:"PortableLauncher.cs" /c:"StationLauncher.cs" "%ALL%" >"%LIST%"

if exist "%NEW%" del "%NEW%" >nul 2>&1
"%CSC%" /nologo /target:winexe /platform:x64 /reference:System.Windows.Forms.dll /reference:System.Drawing.dll /reference:System.Web.Extensions.dll /reference:System.Management.dll /win32manifest:"%SRC%\StationUI.manifest" /out:"%NEW%" @"%LIST%" >>"%LOG%" 2>&1
if errorlevel 1 goto compilefail
if not exist "%NEW%" goto compilefail

echo 编译通过，正在替换 StationUI.exe ...
copy /y "%NEW%" "%OUT%" >>"%LOG%" 2>&1
if errorlevel 1 goto copyfail

for %%A in ("%OUT%") do set "STAMP=%%~tA"
echo.
echo ============================================
echo   编译成功
echo   新 exe 时间：%STAMP%
echo   位置：%OUT%
echo ============================================
echo.
echo 双击 MS01.exe 启动即可。
>"%ROOT%files\app\.ui_built" echo built
if not defined SILENT pause
exit /b 0

:compilefail
echo.
echo ============================================
echo   编译失败，原 StationUI.exe 没有改动。
echo   错误日志：%LOG%
echo ============================================
findstr /i /c:"error" "%LOG%"
echo.
if not defined SILENT pause
exit /b 1

:copyfail
echo.
echo 编译成功但替换失败：StationUI.exe 正在运行。
echo 请先关掉上位机窗口，再运行本脚本。
if not defined SILENT pause
exit /b 1
