#!/usr/bin/env bash
# À lancer sur la VM Ubuntu (ROS 2 Humble) : démarre la partie ONA (simulateurs ROS 2, bridge sécurisé,
# Foxglove) et la branche sur le poste de commandement qui tourne sous Windows (DEMARRER-AVEC-VM.bat).
#
#   bash DEMARRER-VM.sh                 trouve le PC Windows tout seul, robots simulés
#   bash DEMARRER-VM.sh 192.168.56.1    avec l'adresse du PC Windows
#   bash DEMARRER-VM.sh --reels         sans simulateurs : vrais robots / vraies données de la Team 1
#   bash DEMARRER-VM.sh <IP> --gazebo   lance aussi la simulation de l'équipe (living_map_ws, Gazebo sans fenêtre + RViz)
#   bash DEMARRER-VM.sh <IP> --gazebo-gui   idem, avec la fenêtre 3D de Gazebo (plus lourd)
set -e
cd "$(dirname "$0")"

echo "== The Living Map : ONA sur la VM =="
[ -f /opt/ros/humble/setup.bash ] || { echo "ROS 2 Humble introuvable (/opt/ros/humble)."; exit 1; }

HOST=""
for a in "$@"; do [[ "$a" != --* ]] && HOST="$a"; done

# Cherche le PC Windows : la passerelle de la VM, puis les adresses habituelles de VirtualBox / VMware
find_pc() {
  local port=$1 gw ip
  gw=$(ip route 2>/dev/null | awk '/default/ {print $3; exit}')
  for ip in "$HOST" "$gw" "${gw%.*}.1" "${gw%.*}.2" 10.0.2.2 192.168.56.1; do
    [ -n "$ip" ] && timeout 1 bash -c "</dev/tcp/$ip/$port" 2>/dev/null && { echo "$ip"; return 0; }
  done
  return 1
}

# Première fois : les clés ne sont pas dans git (dépôt public). On les récupère auprès du PC, avec un code.
if [ ! -f .env ]; then
  echo
  echo "Première fois sur cette VM : il faut récupérer les clés du poste de commandement."
  echo "  1. Sur Windows, double-cliquez PREPARER-VM.bat : un code s'affiche."
  echo "  2. Tapez ce code ici."
  echo
  read -rp "Code affiché sur Windows : " CODE
  CODE=$(echo "$CODE" | tr -d '[:space:]' | tr 'A-Z' 'a-z')
  echo "Recherche du PC Windows (port 8099)..."
  PC=$(find_pc 8099) || { echo "PC introuvable. PREPARER-VM.bat est-il ouvert ? Sinon : bash DEMARRER-VM.sh <adresse IPv4 du PC>"; exit 1; }
  echo "    trouvé : $PC"
  python3 - "$PC" "$CODE" <<'PY' || exit 1
import io, sys, urllib.error, urllib.request, zipfile
pc, code = sys.argv[1], sys.argv[2]
try:
    data = urllib.request.urlopen(f"http://{pc}:8099/{code}", timeout=10).read()
except urllib.error.HTTPError:
    print("    Code refusé. Vérifiez-le (ex. ab3k-9xqm) et relancez : bash DEMARRER-VM.sh"); sys.exit(1)
except Exception as e:
    print(f"    Échec du téléchargement : {e}"); sys.exit(1)
z = zipfile.ZipFile(io.BytesIO(data))
z.extractall(".")
print(f"    {len(z.namelist())} fichiers de clés installés.")
PY
  sed -i 's/\r$//' .env
  chmod -R go-rwx secrets broker/certs 2>/dev/null || true
fi

echo "1/4 Dépendances..."
python3 -c "import paho.mqtt, cryptography, numpy" 2>/dev/null || pip3 install --user -q "paho-mqtt>=2.1,<3" "cryptography>=42" numpy
dpkg -s ros-humble-foxglove-msgs >/dev/null 2>&1 || sudo apt-get install -y -q ros-humble-foxglove-bridge ros-humble-foxglove-msgs

echo "2/4 Recherche du poste de commandement (port 8883)..."
# Le poste peut encore être en train de démarrer sous Windows : on l'attend jusqu'à 5 minutes
PC_FOUND=""
for i in $(seq 1 60); do
  PC_FOUND=$(find_pc 8883) && break
  [ "$i" = 1 ] && echo -n "    en attente du PC (DEMARRER-AVEC-VM.bat doit afficher « Maintenant, sur la VM »)"
  echo -n "."
  sleep 4
done
echo
HOST="$PC_FOUND"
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
set +e; source /opt/ros/humble/setup.bash
SIM=true; for a in "$@"; do [ "$a" = "--reels" ] && SIM=false; done
GAZEBO=""; for a in "$@"; do [ "$a" = "--gazebo" ] && GAZEBO=false; [ "$a" = "--gazebo-gui" ] && GAZEBO=true; done
if [ -n "$GAZEBO" ]; then
  # Simulation de l'équipe (living_map_ws, dans ce dépôt) : compilée au premier lancement
  if [ ! -f living_map_ws/install/setup.bash ]; then
    echo "    Première fois : installation et compilation de la simulation de l'équipe..."
    bash integration/installer_simulation.sh || { echo "Installation impossible (voir ci-dessus)."; exit 1; }
  fi
  source living_map_ws/install/setup.bash
  mkdir -p logs
  echo "    Lancement de Gazebo (journal : logs/gazebo.txt)..."
  ros2 launch living_map sim.launch.py gui:=$GAZEBO > logs/gazebo.txt 2>&1 &
  GZ_PID=$!
  trap 'kill $GZ_PID 2>/dev/null; pkill -f gzserver 2>/dev/null; pkill -f gzclient 2>/dev/null' EXIT INT TERM
  echo -n "    Attente des robots"
  for i in $(seq 1 60); do
    timeout 3 ros2 topic list 2>/dev/null | grep -q '^/writer1/scan$' && break
    echo -n "."; sleep 2
  done
  echo
  SIM=false
fi
# La simulation de l'équipe (living_map_ws : Gazebo, writer1/writer2/executor) tourne déjà ?
# Alors on n'ajoute pas nos faux robots : le pont lit ses cibles, ses robots et ses LiDAR.
if [ "$SIM" = true ] && timeout 8 ros2 topic list 2>/dev/null | grep -qE '^/writer[0-9]+/scan$'; then
  echo "    Simulation de l'équipe détectée (living_map_ws) : pas de faux robots, carte construite avec leurs LiDAR."
  SIM=false
  if ! timeout 8 ros2 topic list 2>/dev/null | grep -q '^/ona/mission_proposal$'; then
    echo "    ATTENTION : l'Executor partira sans validation du poste de commandement. Une seule fois :"
    echo "      python3 integration/patch_living_map_ws.py ~/livmap/living_map_ws"
    echo "      cd ~/livmap/living_map_ws && colcon build --packages-select living_map   (puis relancer sim.launch.py)"
  fi
fi
# Foxglove se connecte à la VM : on ajoute ses adresses au certificat local (même autorité, déjà approuvée par Windows)
VM_IPS=$(hostname -I 2>/dev/null)
python3 scripts/setup.py --add-hosts $(for ip in $VM_IPS; do printf -- '--host %s ' "$ip"; done) >/dev/null || true
echo "    Foxglove (sur Windows) : Open connection > Foxglove WebSocket > wss://${VM_IPS%% *}:8765"
if [ -n "$GAZEBO" ]; then
  ros2 launch ros2/launch/ona_stack.launch.py sim:=$SIM sim_ona:=$SIM
else
  exec ros2 launch ros2/launch/ona_stack.launch.py sim:=$SIM sim_ona:=$SIM
fi
