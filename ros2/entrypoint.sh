#!/bin/bash
set -e
source /opt/ros/humble/setup.bash
cd /app

# 1. Pont Foxglove (debug) : wss://<hote>:8765, TLS + lecture seule + liste blanche (FOXGLOVE_TLS=0 pour ws:// sans TLS)
if [ "${FOXGLOVE_TLS:-1}" = "1" ] && [ -f /app/broker/certs/server.crt ]; then
  ros2 run foxglove_bridge foxglove_bridge --ros-args --params-file /app/foxglove_bridge.yaml &
else
  echo "ATTENTION : Foxglove sans TLS (ws://)"
  ros2 launch foxglove_bridge foxglove_bridge_launch.xml port:=8765 &
fi

# 2. Faux Writer (odom, tf, scan, batterie, diagnostics + pannes simulees)
python3 /app/writer_sim_node.py &

# 3. Faux ONA : cibles sur /ona/parsed_targets (desactiver avec SIM_ONA=0 quand l'equipe 1 publie)
if [ "${SIM_ONA:-1}" = "1" ]; then
  python3 /app/parsed_targets_sim.py &
fi

# 4. Faux Executor : recoit /executor/mission, se deplace jusqu'a la balise
python3 /app/executor_sim_node.py &

# 5. Visualisation Foxglove (carte GeoJSON, diagnostics par cible)
python3 /app/foxglove_viz.py &

# 6. Pont ROS 2 <-> MQTT securise (TLS mutuel + signatures) <-> poste de commandement
python3 /app/ros_mqtt_bridge.py &

# Si un processus s'arrete, le conteneur s'arrete (et redemarre)
wait -n
exit $?
