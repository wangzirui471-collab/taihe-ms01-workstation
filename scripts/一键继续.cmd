@echo off
chcp 936 >nul
title MS01 一键继续
setlocal
set "ROOT=%~dp0"
rem 训练工程不在感知台包内，路径按需改；用 IRPOSE_ROOT 覆盖默认值。
if not defined IRPOSE_ROOT set "IRPOSE_ROOT=D:\ai\ir-pose"
echo.
echo   1/2  后台打开训练窗口（最小化，别关它）
if exist "%IRPOSE_ROOT%\继续训练.cmd" (
  start "MS01 训练" /min "%IRPOSE_ROOT%\继续训练.cmd"
  timeout /t 8 /nobreak >nul
) else (
  echo   [SKIP] 没找到 %IRPOSE_ROOT%\继续训练.cmd，跳过训练，只做界面同步
)
echo.
echo   2/2  同步界面并启动上位机
echo.
call "%ROOT%同步COCO界面.cmd"
