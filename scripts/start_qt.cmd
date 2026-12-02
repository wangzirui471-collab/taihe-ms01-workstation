@echo off
chcp 65001 >nul
setlocal
set "ROOT=%~dp0.."
set "MAIN=%ROOT%\station\qt\main.py"

where py >nul 2>&1
if not errorlevel 1 (
    py -3.12 -c "import PyQt5" >nul 2>&1
    if not errorlevel 1 (
        start "Taihe-MS01-Qt" /b py -3.12 "%MAIN%" %*
        exit /b 0
    )
)

if exist "C:\ProgramData\anaconda3\python.exe" (
    "C:\ProgramData\anaconda3\python.exe" -c "import PyQt5" >nul 2>&1
    if not errorlevel 1 (
        start "Taihe-MS01-Qt" /b "C:\ProgramData\anaconda3\python.exe" "%MAIN%" %*
        exit /b 0
    )
)

python "%MAIN%" %*
endlocal
