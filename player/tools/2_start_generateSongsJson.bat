@echo off
chcp 65001 >nul
title 生成歌曲配置
cd /d "%~dp0"
py -3 -B generateSongsJson.py
pause