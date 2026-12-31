@echo off
setlocal
pushd "%~dp0" || exit /b 1
if exist ".venv\Scripts\python.exe" goto deps
where py >nul 2>&1
if errorlevel 1 (
  python -m venv .venv
) else (
  py -3 -m venv .venv
)
if errorlevel 1 goto fail
:deps
".venv\Scripts\python.exe" -c "import sys; assert sys.version_info >= (3,10)"
if errorlevel 1 goto fail
".venv\Scripts\python.exe" -m pip install --only-binary=:all: "numpy>=1.24,<3"
if errorlevel 1 goto fail
echo Done. Run start.cmd to open AutoReview.
popd
pause
exit /b 0
:fail
echo Setup failed. Check Python 3.10+, and pip connectivity.
popd
pause
exit /b 1
