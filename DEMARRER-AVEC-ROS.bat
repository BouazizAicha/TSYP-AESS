@echo off
rem Double-cliquez : poste de commandement + ROS 2 complet (simulateurs, bridge, Foxglove).
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "scripts\demarrer.ps1" -Mode ros
echo.
pause
