"""Lance le côté ONA sous ROS 2 sur la VM (sans Docker) : mêmes nœuds que ros2/entrypoint.sh.

  source /opt/ros/humble/setup.bash
  ros2 launch ros2/launch/ona_stack.launch.py                  # simulateurs + bridge sécurisé + Foxglove
  ros2 launch ros2/launch/ona_stack.launch.py sim_ona:=false   # avec les vraies cibles de la Team 1
  ros2 launch ros2/launch/ona_stack.launch.py sim:=false       # vrais robots : ni faux Writer ni faux Executor
  ros2 launch ros2/launch/ona_stack.launch.py tls:=false       # Foxglove sans TLS (débogage seulement)

Foxglove : wss://<IP de la VM>:8765, puis importer foxglove/living_map_robot_health.json et foxglove/living-map-layout.json.

Sécurité du Foxglove Bridge : TLS (certificat de scripts/setup.py, lancé avec --host <IP de la VM>),
lecture seule (aucune publication, aucun service, aucun paramètre), liste blanche de topics.
Paramètres à vérifier sur votre version avec :  ros2 param dump /foxglove_bridge
"""
from pathlib import Path

from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument, ExecuteProcess, OpaqueFunction
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node

ROS2 = Path(__file__).resolve().parents[1]
ROOT = ROS2.parent


def _tls_paths() -> tuple[str, str]:
    env = {}
    if (ROOT / ".env").exists():
        for line in (ROOT / ".env").read_bytes().decode("utf-8", errors="replace").splitlines():
            if "=" in line and not line.startswith("#"):
                k, v = line.split("=", 1)
                env[k.strip()] = v.strip()
    res = lambda p: str(p if Path(p).is_absolute() else ROOT / p)  # noqa: E731
    return res(env.get("TLS_CERT", "broker/certs/server.crt")), res(env.get("TLS_KEY", "broker/certs/server.key"))


def _setup(context):
    arg = lambda name: LaunchConfiguration(name).perform(context) == "true"  # noqa: E731
    cert, key = _tls_paths()
    params = {
        "port": 8765,
        "address": "0.0.0.0",
        "tls": arg("tls"),
        "certfile": cert if arg("tls") else "",
        "keyfile": key if arg("tls") else "",
        "topic_whitelist": ["^/ona/.*", "^/executor/.*", "^/writer[0-9]*/.*", "^/rfid/.*", "^/odom$", "^/scan$",
                            "^/tf$", "^/tf_static$",
                            "^/battery_state$", "^/viz/.*", "^/diagnostics$", "^/rosout$"],
        "client_topic_whitelist": ["^$"],
        "service_whitelist": ["^$"],
        "param_whitelist": ["^$"],
        "capabilities": ["connectionGraph"],
        "send_buffer_limit": 10000000,
    }
    py = lambda name: ExecuteProcess(cmd=["python3", str(ROS2 / name)], output="screen")  # noqa: E731
    actions = [Node(package="foxglove_bridge", executable="foxglove_bridge", name="foxglove_bridge",
                    parameters=[params], output="screen"),
               py("foxglove_viz.py"), py("ros_mqtt_bridge.py")]
    if arg("sim"):
        actions += [py("writer_sim_node.py"), py("executor_sim_node.py")]
    if arg("sim_ona"):
        actions.append(py("parsed_targets_sim.py"))
    return actions


def generate_launch_description():
    return LaunchDescription([
        DeclareLaunchArgument("tls", default_value="true"),
        DeclareLaunchArgument("sim", default_value="true", description="faux Writer et faux Executor"),
        DeclareLaunchArgument("sim_ona", default_value="true", description="fausses cibles en attendant la Team 1"),
        OpaqueFunction(function=_setup),
    ])
