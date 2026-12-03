@echo off
rem Double-cliquez : arrete tous les services.
cd /d "%~dp0"
docker compose --profile sim --profile ros down
echo.
echo Tout est arrete.
pause
