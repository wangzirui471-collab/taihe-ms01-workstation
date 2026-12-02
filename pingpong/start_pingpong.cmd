@echo off
chcp 936 >nul
title MS01 体感乒乓
setlocal
set "DIR=%~dp0"
rem 去掉路径末尾的反斜杠：带尾斜杠传给 --directory 会被当成转义引号，参数会断。
set "ROOT=%DIR:~0,-1%"
set "PY=%DIR%..\runtime\python.exe"
if not exist "%PY%" set "PY=D:\MS01_delivery_20261118\files\runtime\python.exe"
if not exist "%PY%" (
    echo [ERROR] 没找到 python.exe
    echo         %PY%
    pause
    exit /b 1
)

set "PAGE=%DIR%index.html"
if not exist "%PAGE%" (
    echo [ERROR] 没找到 index.html
    echo         %PAGE%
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
    echo          请先在感知台「实时感知」页确认相机在采集。
    echo.
)

rem ---- 骨骼转发服务 8770（与跑酷/FPS 的 8765 互不影响） ----
netstat -ano | findstr ":8770 " >nul
if errorlevel 1 (
    echo   [1/4] 启动骨骼转发服务 8770 ...
    if /i "%~1"=="mock" (
        start "PP-Bridge" /min "%PY%" -u "%DIR%bridge\pose_pingpong.py" --port 8770 --mock
    ) else (
        start "PP-Bridge" /min "%PY%" -u "%DIR%bridge\pose_pingpong.py" --port 8770 --stat
    )
    "%WINDIR%\System32\timeout.exe" /t 2 /nobreak >nul
) else (
    echo   [1/4] 8770 已在运行，复用
)

rem ---- 静态服务 8772：给浏览器一个 http 源 ----
rem file:// 下浏览器禁止读取本地 .glb，人物头模会退化成粗糙低模。
rem 有了 http 源，6 个精细头模（每个约 1.8MB）才能正常加载。
netstat -ano | findstr ":8772 " >nul
if errorlevel 1 (
    echo   [2/4] 启动静态服务 8772 ...
    start "PP-Web" /min "%PY%" -m http.server 8772 --bind 127.0.0.1 --directory "%ROOT%"
    "%WINDIR%\System32\timeout.exe" /t 2 /nobreak >nul
) else (
    echo   [2/4] 8772 已在运行，复用
)

rem ---- 打开游戏：优先 http，起不来才退回 file:// ----
set "URL=http://127.0.0.1:8772/index.html#pose"
netstat -ano | findstr ":8772 " >nul
if errorlevel 1 set "URL=file:///%DIR:\=/%index.html#pose"
echo   [3/4] 打开体感乒乓 ...
echo         %URL%
start "" "%URL%"

echo   [4/4] 已打开。本窗口可以关掉，服务和游戏都在后台。
echo.
echo   提示：站到相机正前方 1.5~2.5 米，手抬起来就会发球。
"%WINDIR%\System32\timeout.exe" /t 5 /nobreak >nul
endlocal
exit /b 0
