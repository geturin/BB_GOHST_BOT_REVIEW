@echo off
setlocal
pushd "%~dp0" || exit /b 1
set "PATH=%~dp0runtime\ffmpeg;%PATH%"
if exist "runtime\python\python.exe" (
  "runtime\python\python.exe" -B -X utf8 studio.py
) else if exist ".venv\Scripts\python.exe" (
  ".venv\Scripts\python.exe" -B -X utf8 studio.py
) else (
  python -B -X utf8 studio.py
)
if errorlevel 1 pause
popd
