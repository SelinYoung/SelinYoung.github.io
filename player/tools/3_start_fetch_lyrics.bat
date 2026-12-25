@echo off
chcp 65001 >nul
title 歌词抓取工具
cd /d "%~dp0"
py -3 -B fetch_lyrics.py
echo.
pause
