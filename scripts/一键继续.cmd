@echo off
chcp 936 >nul
title MS01 一键继续
echo.
echo   1/2  后台打开训练窗口（最小化，别关它）
start "MS01 训练" /min "D:\ai\ir-pose\继续训练.cmd"
timeout /t 8 /nobreak >nul
echo.
echo   2/2  同步界面并启动上位机
echo.
call "D:\MS01_delivery_20261118\同步COCO界面.cmd"
