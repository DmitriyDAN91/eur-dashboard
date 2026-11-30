@echo off
rem Remove the daily update from Windows Task Scheduler. Files in this folder are not touched.
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File ".agents\skills\eur-dashboard\scripts\windows\setup_schedule.ps1" -Remove
pause
