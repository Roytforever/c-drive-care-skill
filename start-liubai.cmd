@echo off
setlocal DisableDelayedExpansion
set "LIUBAI_PYTHON=%~dp0python\python.exe"
if exist "%LIUBAI_PYTHON%" goto :launch
if exist "%~dp0package.json" goto :checkout
echo Please extract the entire Windows ZIP to a folder before starting Liubai. 1>&2
if "%~1"=="" pause
exit /b 1

:checkout
set "LIUBAI_PYTHON=python"
:launch
if "%~1"=="" goto :double_click
"%LIUBAI_PYTHON%" -B -X utf8 "%~dp0scripts\launch_report.py" %*
exit /b %errorlevel%

:double_click
"%LIUBAI_PYTHON%" -B -X utf8 "%~dp0scripts\launch_report.py" --open
set "LIUBAI_STATUS=%errorlevel%"
if not "%LIUBAI_STATUS%"=="0" pause
exit /b %LIUBAI_STATUS%
