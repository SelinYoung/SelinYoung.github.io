@echo off
chcp 65001 >nul
title 生成歌曲清单
cd /d "%~dp0"
cd ..
cd m
dir *.mp3 *.flac *.ogg /b >../music_list.txt

echo.
echo 处理完毕
echo.
pause