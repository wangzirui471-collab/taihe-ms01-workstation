@echo off
chcp 936 >nul
title MS01 体感乒乓
setlocal EnableDelayedExpansion
set "DIR=%~dp0"
rem 去掉路径末尾的反斜杠：带尾斜杠传给 --directory 会被当成转义引号，参数会断。
set "ROOT=%DIR:~0,-1%"

if defined MS01_PYTHON (
    set "_TRY_PY=%MS01_PYTHON:pythonw.exe=python.exe%"
    if exist "!_TRY_PY!" set "MS01_PYTHON=!_TRY_PY!"
)
set "PY="
for %%P in (
    "%MS01_PYTHON%"
    "%DIR%..\runtime\python.exe"
    "%DIR%..\files\runtime\python.exe"
    "D:\MS01_delivery_20261118\files\runtime\python.exe"
    "D:\CodexArchive\2026-10-22\https-github-com-ultralytics-ultralytics-https\outputs\windows_delivery\MS01_Windows_Portable\runtime\python.exe"
    "C:\ProgramData\anaconda3\python.exe"
) do (
    if not defined PY if not "%%~P"=="" if exist "%%~P" set "PY=%%~P"
)
if not defined PY (
    for /f "delims=" %%P in ('where python 2^>nul') do if not defined PY set "PY=%%~P"
)
if not defined PY (
    echo [ERROR] 没找到可用的 python.exe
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

rem ---- 感知台是否在跑：优先找当前工作站输出的最新关键点文件 ----
set "KP="
for %%G in (
    "%DIR%..\files\outputs\hand_face_viewer\latest_keypoints.json"
    "%DIR%..\files\outputs\local_*\latest_keypoints.json"
    "%DIR%..\outputs\hand_face_viewer\latest_keypoints.json"
    "%DIR%..\outputs\local_*\latest_keypoints.json"
) do (
    if not defined KP (
        for /f "delims=" %%f in ('dir /b /s /o-d "%%~G" 2^>nul') do if not defined KP set "KP=%%f"
    )
)
if not defined KP (
    echo   [提示] 还没找到骨骼关键点文件。
    echo          请先在感知台「实时感知」页确认相机在采集。
    echo.
)

set "ROOT_ARGS="
if defined MS01_PINGPONG_ROOT (
    set "ROOT_ARGS=!ROOT_ARGS! --root "%MS01_PINGPONG_ROOT%""
)
if exist "%DIR%..\files\outputs" (
    for %%D in ("%DIR%..\files\outputs") do set "ROOT_ARGS=!ROOT_ARGS! --root "%%~fD""
)
for %%D in ("%DIR%..\outputs") do set "ROOT_ARGS=!ROOT_ARGS! --root "%%~fD""

rem ---- 骨骼转发服务 8770（与跑酷/FPS 的 8765 互不影响） ----
call :is_listening 8770
if errorlevel 1 (
    echo   [1/4] 启动骨骼转发服务 8770 ...
    if /i "%~1"=="mock" (
        start "PP-Bridge" /min "%PY%" -u "%DIR%bridge\pose_pingpong.py" --port 8770 --mock
    ) else (
        start "PP-Bridge" /min "%PY%" -u "%DIR%bridge\pose_pingpong.py" --port 8770 !ROOT_ARGS! --stat
    )
    call :wait_listener 8770
) else (
    echo   [1/4] 8770 已在运行，复用
)

rem ---- 静态服务 8772：给浏览器一个 http 源 ----
rem file:// 下浏览器禁止读取本地 .glb，人物头模会退化成粗糙低模。
rem 有了 http 源，6 个精细头模（每个约 1.8MB）才能正常加载。
call :is_listening 8772
if errorlevel 1 (
    echo   [2/4] 启动静态服务 8772 ...
    start "PP-Web" /min "%PY%" -m http.server 8772 --bind 127.0.0.1 --directory "%ROOT%"
    call :wait_listener 8772
) else (
    echo   [2/4] 8772 已在运行，复用
)

rem ---- 打开游戏：优先 http，起不来才退回 file:// ----
set "URL=http://127.0.0.1:8772/index.html#pose"
call :is_listening 8772
if errorlevel 1 set "URL=file:///%DIR:\=/%index.html#pose"
echo   [3/4] 打开体感乒乓 ...
echo         %URL%
if not "%PP_NO_BROWSER%"=="1" (
    start "" "%URL%"
)

echo   [4/4] 已打开。本窗口可以关掉，服务和游戏都在后台。
echo.
echo   提示：站到相机正前方 1.5~2.5 米，手抬起来就会发球。
if not "%PP_NO_BROWSER%"=="1" (
    "%WINDIR%\System32\timeout.exe" /t 5 /nobreak >nul
)
endlocal
exit /b 0

rem 只认本机正在监听的 TCP 端口，避免把 TIME_WAIT 当成服务仍在线。
:is_listening
"%WINDIR%\System32\netstat.exe" -an -p TCP | "%WINDIR%\System32\findstr.exe" /r /c:"127\.0\.0\.1:%~1  *0\.0\.0\.0:0  *LISTENING" /c:"0\.0\.0\.0:%~1  *0\.0\.0\.0:0  *LISTENING" >nul
exit /b %errorlevel%

:wait_listener
for /l %%i in (1,1,6) do (
    call :is_listening %~1
    if not errorlevel 1 exit /b 0
    "%WINDIR%\System32\ping.exe" 127.0.0.1 -n 2 >nul
)
exit /b 1
