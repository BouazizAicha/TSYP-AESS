#!/usr/bin/env bash
# À lancer sur la VM Ubuntu (ROS 2 Humble) : démarre la partie ONA (simulateurs ROS 2, bridge sécurisé,
# Foxglove) et la branche sur le poste de commandement qui tourne sous Windows (DEMARRER-AVEC-VM.bat).
#
#   bash DEMARRER-VM.sh                 trouve le PC Windows tout seul, robots simulés
#   bash DEMARRER-VM.sh 192.168.56.1    avec l'adresse du PC Windows
#   bash DEMARRER-VM.sh --reels         sans simulateurs : vrais robots / vraies données de la Team 1
set -e
cd "$(dirname "$0")"

echo "== The Living Map : ONA sur la VM =="
[ -f .env ] || { echo "Il manque .env : copiez TOUT le dossier TSYP-AESS depuis Windows (avec .env, secrets/ et broker/)."; exit 1; }
[ -f /opt/ros/humble/setup.bash ] || { echo "ROS 2 Humble introuvable (/opt/ros/humble)."; exit 1; }

echo "1/4 Dépendances..."
python3 -c "import paho.mqtt, cryptography" 2>/dev/null || pip3 install --user -q "paho-mqtt>=2.1,<3" "cryptography>=42"
dpkg -s ros-humble-foxglove-msgs >/dev/null 2>&1 || sudo apt-get install -y -q ros-humble-foxglove-bridge ros-humble-foxglove-msgs

echo "2/4 Recherche du poste de commandement (port 8883)..."
HOST=""
for a in "$@"; do [[ "$a" != --* ]] && HOST="$a"; done
if [ -z "$HOST" ]; then
  GW=$(ip route | awk '/default/ {print $3; exit}')
  for ip in "$GW" "${GW%.*}.1" 10.0.2.2 192.168.56.1; do
    [ -n "$ip" ] && timeout 1 bash -c "</dev/tcp/$ip/8883" 2>/dev/null && HOST="$ip" && break
  done
fi
if [ -z "$HOST" ]; then
  echo "Poste de commandement introuvable. Sur Windows : lancez DEMARRER-AVEC-VM.bat, puis ici :"
  echo "   bash DEMARRER-VM.sh <adresse IPv4 du PC Windows>   (commande ipconfig sous Windows)"
  exit 1
fi
echo "    trouvé : $HOST"
export MQTT_HOST="$HOST" MQTT_PORT=8883

echo "3/4 Test de la connexion sécurisée..."
python3 - <<'PY' || exit 1
import os, sys, time
sys.path.insert(0, os.getcwd())
from pycommon.env import load_env, make_client
env = load_env()
c = make_client(env, "MQTT_ONA", "ona-test", persistent=False)
res = {}
c.on_connect = lambda *a: res.setdefault("rc", a[3])
try:
    c.connect(env["MQTT_HOST"], int(env["MQTT_PORT"]), keepalive=10)
    c.loop_start()
    for _ in range(50):
        if "rc" in res:
            break
        time.sleep(0.1)
    c.disconnect(); c.loop_stop()
except Exception as e:
    res["err"] = e
rc, err = res.get("rc"), res.get("err")
if rc is not None and not rc.is_failure:
    print("    connexion OK (TLS mutuel + mot de passe)")
    sys.exit(0)
host = env["MQTT_HOST"]
print(f"    ÉCHEC de connexion à {host}:{env['MQTT_PORT']} ({err or rc or 'pas de réponse'}).")
msg = str(err or rc or "")
if "certificate" in msg.lower() or "hostname" in msg.lower() or "ip address mismatch" in msg.lower():
    print(f"    Le certificat du PC ne contient pas l'adresse {host}. Sur Windows, relancez DEMARRER-AVEC-VM.bat")
    print(f"    (il ajoute les adresses du PC au certificat), ou ici : bash DEMARRER-VM.sh <autre adresse du PC>.")
elif "refused" in msg.lower() or "timed out" in msg.lower() or not msg:
    print("    Le PC ne répond pas sur le port 8883 : DEMARRER-AVEC-VM.bat est-il lancé ? Pare-feu Windows ?")
else:
    print("    Le dossier copié sur la VM vient-il bien du même PC (mêmes .env, secrets/ et broker/) ?")
sys.exit(1)
PY

echo "4/4 Démarrage de ROS 2 (Ctrl+C pour arrêter)..."
SIM=true; for a in "$@"; do [ "$a" = "--reels" ] && SIM=false; done
# Foxglove se connecte à la VM : on ajoute ses adresses au certificat local (même autorité, déjà approuvée par Windows)
VM_IPS=$(hostname -I 2>/dev/null)
python3 scripts/setup.py --add-hosts $(for ip in $VM_IPS; do printf -- '--host %s ' "$ip"; done) >/dev/null || true
set +e; source /opt/ros/humble/setup.bash
echo "    Foxglove (sur Windows) : Open connection > Foxglove WebSocket > wss://${VM_IPS%% *}:8765"
exec ros2 launch ros2/launch/ona_stack.launch.py sim:=$SIM sim_ona:=$SIM
