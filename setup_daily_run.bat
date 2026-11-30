@echo off
rem Register the daily update in Windows Task Scheduler (time: config\settings.json, "schedule_time"),
rem then run it once now and show a test notification.
rem   setup_daily_run.bat          set up
rem   setup_daily_run.bat 09:15    set up at another time
setlocal
chcp 65001 >nul
cd /d "%~dp0"
if "%~1"=="" (
  powershell -NoProfile -ExecutionPolicy Bypass -File ".agents\skills\eur-dashboard\scripts\windows\setup_schedule.ps1"
) else (
  powershell -NoProfile -ExecutionPolicy Bypass -File ".agents\skills\eur-dashboard\scripts\windows\setup_schedule.ps1" -Time "%~1"
)
if errorlevel 1 (
  pause
  exit /b 1
)
echo.
echo First run now:
call update_dashboard.bat setup
