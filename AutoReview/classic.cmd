@echo off
setlocal
pushd "%~dp0" || exit /b 1
if exist ".venv\Scripts\python.exe" (
  ".venv\Scripts\python.exe" -X utf8 -B launch.py
) else (
  where python >nul 2>&1
  if errorlevel 1 (
    py -3 -X utf8 -B launch.py
  ) else (
    python -X utf8 -B launch.py
  )
)
set "rc=%errorlevel%"
if not "%rc%"=="0" (
  echo BBCF AutoReview needs Python 3.10+ with Tcl/Tk and NumPy.
  pause
)
popd
exit /b %rc%
