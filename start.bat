@echo off
setlocal
chcp 65001 >nul
pushd "%~dp0" || exit /b 1
where py >nul 2>&1
if errorlevel 1 goto try_python
py -3 -c "import sys; sys.exit(sys.version_info < (3, 9))" >nul 2>&1
if errorlevel 1 goto try_python
py -3 -B scripts\server.py --open %*
goto finished

:try_python
where python >nul 2>&1
if errorlevel 1 goto no_python
python -c "import sys; sys.exit(sys.version_info < (3, 9))" >nul 2>&1
if errorlevel 1 goto no_python
python -B scripts\server.py --open %*
goto finished

:no_python
echo Python 3.9 or newer is needed. Install it from https://www.python.org/downloads/windows/ and enable Add Python to PATH.
pause
popd
exit /b 1

:finished
set "result=%errorlevel%"
if not "%result%"=="0" pause
popd
exit /b %result%
