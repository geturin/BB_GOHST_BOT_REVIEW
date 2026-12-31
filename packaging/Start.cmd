@echo off
setlocal EnableExtensions DisableDelayedExpansion
chcp 65001 >nul
title RE:FRAME - BBCF Replay Review
pushd "%~dp0" || exit /b 1
if not exist "dinput8.dll" goto missing
if not exist "AutoReview\runtime\python\python.exe" goto missing
if not exist "AutoReview\runtime\ffmpeg\ffmpeg.exe" goto missing
if not exist "AutoReview\runtime\ffmpeg\ffprobe.exe" goto missing
if not exist "AutoReview\studio.py" goto missing
cd AutoReview || goto missing
set "PATH=%CD%\runtime\ffmpeg;%PATH%"
"runtime\python\python.exe" -B -X utf8 -u studio.py
if errorlevel 1 goto failed
popd
exit /b 0

:missing
echo 文件不完整。请先将 Windows 完整包全部解压到新文件夹，保留 dinput8.dll 和 AutoReview 目录。
echo Files are missing. Extract the whole Windows ZIP before starting.
goto stop

:failed
echo 工作台启动失败。请检查上方错误信息，请勿公开包含会话令牌的本地地址。
:stop
pause
popd
exit /b 1
