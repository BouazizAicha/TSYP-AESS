#!/usr/bin/env bash
# Installe et compile la simulation de l'équipe (living_map_ws : Gazebo, 2 Writers, 1 Executor) sur la VM.
# Une seule fois (5 à 15 min selon la connexion). Relançable sans risque.
#   bash integration/installer_simulation.sh
set -e
cd "$(dirname "$0")/.."
ROOT=$(pwd)
[ -f /opt/ros/humble/setup.bash ] || { echo "ROS 2 Humble introuvable (/opt/ros/humble)."; exit 1; }

echo "1/2 Paquets ROS nécessaires (Gazebo, xacro, RViz...) : le mot de passe de la VM peut être demandé"
sudo apt-get update -q
sudo apt-get install -y -q ros-humble-gazebo-ros-pkgs ros-humble-gazebo-msgs ros-humble-xacro \
  ros-humble-robot-state-publisher ros-humble-tf2-ros ros-humble-rviz2 ros-humble-rosidl-default-generators \
  python3-colcon-common-extensions python3-yaml python3-numpy

echo "2/2 Compilation de living_map_ws"
set +u
source /opt/ros/humble/setup.bash
cd "$ROOT/living_map_ws"
colcon build --symlink-install
echo
echo "C'est prêt. Pour lancer la démo complète :  cd $ROOT && bash DEMARRER-VM.sh <IP du PC> --gazebo"
