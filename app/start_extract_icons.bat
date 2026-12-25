@echo off
chcp 65001 >nul
title 导出APK清单声明图标
cd /d "%~dp0"
py -3 -B extract_icons.py
echo 10秒后自动退出……
ping 127.0.0.1 -n 11 >nul