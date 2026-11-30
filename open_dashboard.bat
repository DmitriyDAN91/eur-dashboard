@echo off
rem Open the dashboard with every rate fresh: collects NBP, ECB, Tavex, internetowykantor.pl,
rem Revolut and Mastercard, rebuilds eur_dashboard.html and opens it (takes about 10-20 seconds).
setlocal
cd /d "%~dp0"
echo Collecting today's rates, this takes about 10-20 seconds...
call update_dashboard.bat auto
start "" "%~dp0eur_dashboard.html"
