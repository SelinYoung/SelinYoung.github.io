@echo off
chcp 65001 >nul
title 静态音乐库构建程序
cd /d "%~dp0"
py -3 -B build_static.py
pause
