@echo off
rem Double-cliquez la premiere fois sur une VM : affiche un code, a taper sur la VM (bash DEMARRER-VM.sh).
rem La VM recupere alors les cles du poste de commandement par le reseau local. Elles ne passent jamais par GitHub.
cd /d "%~dp0"
echo.
echo   Appairage de la VM ROS 2
echo   ------------------------
if not exist ".env" (
  echo   Lancez d abord DEMARRER-AVEC-VM.bat, puis relancez ce fichier.
  pause
  exit /b 1
)
docker info >nul 2>&1
if errorlevel 1 (
  echo   Docker Desktop n est pas lance : ouvrez-le, puis relancez ce fichier.
  pause
  exit /b 1
)
echo   Adresses de ce PC (si la VM ne le trouve pas toute seule) :
ipconfig | findstr /c:"IPv4"
docker run --rm -it -p 8099:8099 -v "%CD%:/data:ro" python:3.12-slim python -u /data/scripts/pair_server.py /data
echo.
pause
