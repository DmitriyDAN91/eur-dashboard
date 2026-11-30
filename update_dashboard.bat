@echo off
rem Update the EUR dashboard: NBP rates, today's rates from all sources, alerts, page.
rem   update_dashboard.bat         run now and show the output
rem   update_dashboard.bat auto    used by the daily task: output goes to data\run_log.txt
setlocal
chcp 65001 >nul
cd /d "%~dp0"
set "S=.agents\skills\eur-dashboard\scripts"
set "MODE=%~1"
set "PYEXE="

if exist "config\python_path.txt" set /p PYEXE=<"config\python_path.txt"
if defined PYEXE if not exist "%PYEXE%" set "PYEXE="
if not defined PYEXE for /f "delims=" %%i in ('where python 2^>nul') do call :try "%%i"
if not defined PYEXE for /f "delims=" %%i in ('py -3 -c "import sys;print(sys.executable)" 2^>nul') do call :try "%%i"
call :try "%LOCALAPPDATA%\anaconda3\python.exe"
call :try "%USERPROFILE%\anaconda3\python.exe"
call :try "%ProgramData%\anaconda3\python.exe"
call :try "%LOCALAPPDATA%\miniconda3\python.exe"
call :try "%USERPROFILE%\miniconda3\python.exe"
if not defined PYEXE (
  echo Python 3.9+ was not found. Install it from python.org or Anaconda, then run this file again.
  if /i not "%MODE%"=="auto" pause
  exit /b 1
)
if not exist "config\python_path.txt" (>"config\python_path.txt" echo %PYEXE%)
rem Anaconda's Python needs its library folders on PATH to open https connections
for %%d in ("%PYEXE%") do set "PYDIR=%%~dpd"
set "PATH=%PYDIR%;%PYDIR%Library\bin;%PYDIR%Scripts;%PATH%"
set "PYTHONIOENCODING=utf-8"
if not exist data mkdir data

if /i "%MODE%"=="auto" (
  >>data\run_log.txt echo ==== %date% %time% ====
  call :steps >>data\run_log.txt 2>&1
  exit /b 0
)
call :steps
if /i "%MODE%"=="setup" (
  echo.
  echo Test notification:
  "%PYEXE%" "%S%\check_alerts.py" --test
)
echo.
echo Done. Open eur_dashboard.html to see the result.
pause
exit /b 0

:steps
echo --- NBP rates
"%PYEXE%" "%S%\fetch_nbp.py"
echo --- Today's rates
"%PYEXE%" "%S%\collect_rates.py"
echo --- Alerts
"%PYEXE%" "%S%\check_alerts.py"
echo --- Dashboard
"%PYEXE%" "%S%\build_dashboard.py"
exit /b 0

:try
if defined PYEXE exit /b 0
if not exist "%~1" exit /b 0
"%~1" -c "import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)" >nul 2>nul && set "PYEXE=%~1"
exit /b 0
