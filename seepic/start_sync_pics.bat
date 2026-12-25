@echo off
chcp 65001 >nul
title 同步图片库配置
cd /d "%~dp0"
py -3 -B sync_pics.py
echo 10秒后自动退出……
ping 127.0.0.1 -n 11 >nul