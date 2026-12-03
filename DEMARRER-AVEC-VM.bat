@echo off
rem Double-cliquez : poste de commandement seul (broker, dashboard, IA). Les donnees viennent de la VM ROS 2 (DEMARRER-VM.sh).
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "scripts\demarrer.ps1" -Mode vm
echo.
pause
