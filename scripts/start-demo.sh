#!/usr/bin/env bash
# Lance toute la chaîne de démo en arrière-plan : broker, serveur, IA, données simulées.
# Usage : scripts/start-demo.sh [options de mock/mock_ona.py]     (MOCK=0 pour utiliser ROS 2 à la place)
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p logs

[ -f .env ] || { echo "Lancez d'abord : python3 scripts/setup.py"; exit 1; }
[ -d backend/dist ] || { echo "Construisez le serveur : (cd backend && npm ci && npm run build)"; exit 1; }
[ -d dashboard/out ] || { echo "Construisez le dashboard : (cd dashboard && npm ci && npm run build)"; exit 1; }
[ -f logs/pids ] && { echo "Déjà lancé ? Arrêtez d'abord : scripts/stop-demo.sh"; exit 1; }

mosquitto -c "${MOSQUITTO_CONF:-broker/mosquitto.conf}" > logs/mosquitto.log 2>&1 &
echo $! >> logs/pids
sleep 1
(cd backend && exec node dist/main.js) > logs/backend.log 2>&1 &
echo $! >> logs/pids
python3 ai/ai_service.py > logs/ai.log 2>&1 &
echo $! >> logs/pids
sleep 2
if [ "${MOCK:-1}" != "0" ]; then
  python3 mock/mock_ona.py --quiet "$@" > logs/mock.log 2>&1 &
  echo $! >> logs/pids
fi

port=$(grep -E '^BACKEND_PORT=' .env | cut -d= -f2)
echo "Poste de commandement : https://localhost:${port:-3001}"
echo "Identifiants          : secrets/dashboard-credentials.txt"
echo "Journaux              : logs/   ·   arrêt : scripts/stop-demo.sh"
