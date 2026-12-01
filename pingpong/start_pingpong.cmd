@echo off
chcp 936 >nul
title MS01 体感乒乓
setlocal
set "DIR=%~dp0"
set "PY=%DIR%..\runtime\python.exe"
if not exist "%PY%" set "PY=D:\MS01_delivery_20261118\files\runtime\python.exe"
if not exist "%PY%" (
    echo [ERROR] python.exe not found
    echo 找不到 %PY%
    pause
    exit /b 1
)

set "PAGE=%DIR%index.html"
if not exist "%PAGE%" (
    echo [ERROR] 没找到 index.html
    echo %PAGE%
    pause
    exit /b 1
)

echo ============================================================
echo   MS01 体感乒乓
echo ============================================================

rem ---- 感知台是否在跑：找最新的关键点文件 ----
set "KP="
for /f "delims=" %%f in ('dir /b /s /o-d "%DIR%..\outputs\local_*\latest_keypoints.json" 2^>nul') do if not defined KP set "KP=%%f"
if not defined KP (
    echo   [提示] 还没找到骨骼关键点文件。
    echo          若画面里的球拍不动，请先打开感知台「实时感知」页并让人入镜。
    echo.
)

rem ---- 骨骼转发服务 8770（与跑酷/FPS 的 8765 互不影响） ----
netstat -ano | findstr ":8770 " >nul
if errorlevel 1 (
    echo   [1/3] 启动骨骼转发服务 8770 ...
    if /i "%~1"=="mock" (
        start "PP-Bridge" /min "%PY%" -u "%DIR%bridge\pose_pingpong.py" --port 8770 --mock
    ) else (
        start "PP-Bridge" /min "%PY%" -u "%DIR%bridge\pose_pingpong.py" --port 8770 --stat
    )
    "%WINDIR%\System32\timeout.exe" /t 2 /nobreak >nul
) else (
    echo   [1/3] 8770 已在运行，复用
)

rem ---- 用体感模式打开 ----
echo   [2/3] 打开体感乒乓 ...
set "URL=file:///%DIR:\=/%index.html#pose"
start "" "%URL%"

echo   [3/3] 已打开。窗口可以关掉，游戏会继续运行。
echo.
echo   提示：先在游戏里按 I 看动作对照表，再按 C 标定一次。
"%WINDIR%\System32\timeout.exe" /t 5 /nobreak >nul
endlocal
exit /b 0
