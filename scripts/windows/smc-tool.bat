@echo off
rem The operator's tool on a double-click (m5 section 32, #949). ASCII only, CRLF line ends.
setlocal
title SMC - the operator's tool
pushd "%~dp0..\.."
set "PY=%CD%\.venv\Scripts\python.exe"
if defined SMC_PYTHON set "PY=%SMC_PYTHON%"
if not exist "%PY%" goto :no_python
set "PYTHONUTF8=1"
echo Starting the operator's tool. This takes a few seconds.
"%PY%" -m smc.cli tool %*
set "CODE=%ERRORLEVEL%"
popd
if "%CODE%"=="0" exit /b 0
goto :hold

:no_python
echo.
echo The operator's tool cannot start: there is no Python environment at
echo %PY%
echo Ask whoever installed smc on this PC (docs\hardware\microscope-pc-setup.md, section 1).
set "CODE=1"
popd

:hold
echo.
pause
exit /b %CODE%
