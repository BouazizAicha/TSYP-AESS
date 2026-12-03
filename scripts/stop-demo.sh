#!/usr/bin/env bash
# Arrête les processus lancés par scripts/start-demo.sh
cd "$(dirname "$0")/.."
[ -f logs/pids ] || { echo "Rien à arrêter."; exit 0; }
while read -r pid; do kill "$pid" 2>/dev/null || true; done < logs/pids
rm -f logs/pids
echo "Arrêté."
