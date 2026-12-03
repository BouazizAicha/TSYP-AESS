@echo off
rem Double-cliquez : poste de commandement + simulation legere (pas besoin de ROS).
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "scripts\demarrer.ps1" -Mode sim
echo.
pause
