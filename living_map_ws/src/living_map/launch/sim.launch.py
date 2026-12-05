"""The Living Map - full simulation: Gazebo + 2 Writers + 1 Executor + RFID floor + ONA.

ros2 launch living_map sim.launch.py                 # Gazebo GUI + RViz
ros2 launch living_map sim.launch.py gui:=false      # lighter for VirtualBox
ros2 launch living_map sim.launch.py detector:=yolo  # real AI perception
ros2 launch living_map sim.launch.py use_mesh:=false # simple box instead of writer_v1.stl
ros2 launch living_map sim.launch.py min_targets:=1  # Executor leaves after the first target
"""
import os

import xacro
import yaml
from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument, IncludeLaunchDescription, OpaqueFunction, TimerAction
from launch.conditions import IfCondition
from launch.launch_description_sources import PythonLaunchDescriptionSource
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node


def setup(context):
    desc = get_package_share_directory('living_map_description')
    pkg = get_package_share_directory('living_map')
    cfg = yaml.safe_load(open(os.path.join(pkg, 'config', 'mission.yaml')))
    ona, rta, nav = cfg['ona'], cfg['rta'], cfg['nav']
    detector = LaunchConfiguration('detector').perform(context)
    use_mesh = LaunchConfiguration('use_mesh').perform(context)
    sim = {'use_sim_time': True}
    actions = []

    actions.append(IncludeLaunchDescription(
        PythonLaunchDescriptionSource(os.path.join(
            get_package_share_directory('gazebo_ros'), 'launch', 'gazebo.launch.py')),
        launch_arguments={'world': os.path.join(desc, 'worlds', 'usar_maze.world'),
                          'gui': LaunchConfiguration('gui').perform(context)}.items()))

    names = []
    for i, r in enumerate(cfg['robots']):
        name, (x, y, yaw) = r['name'], r['spawn']
        names.append(name)
        urdf = xacro.process_file(os.path.join(desc, 'urdf', 'writer_v1.urdf.xacro'),
                                  mappings={'ns': name, 'color': r.get('color', 'Blue'),
                                            'use_mesh': use_mesh, 'role': r['role'],
                                            'scale': str(r.get('scale', 1.0))}).toxml()
        actions.append(Node(package='robot_state_publisher', executable='robot_state_publisher',
                            namespace=name, output='log',
                            parameters=[sim, {'robot_description': urdf, 'frame_prefix': f'{name}/'}]))
        actions.append(TimerAction(period=4.0 + 1.5 * i, actions=[Node(
            package='gazebo_ros', executable='spawn_entity.py', output='log',
            arguments=['-entity', name, '-topic', f'/{name}/robot_description',
                       '-x', str(x), '-y', str(y), '-z', '0.02', '-Y', str(yaw)])]))
        # Gazebo diff_drive runs with odometry_source=WORLD -> odom frame == world frame
        actions.append(Node(package='tf2_ros', executable='static_transform_publisher', output='log',
                            arguments=['--frame-id', 'world', '--child-frame-id', f'{name}/odom'],
                            parameters=[sim]))

        if r['role'] == 'writer':
            actions.append(Node(package='living_map', executable='writer_explorer', namespace=name,
                                output='screen', parameters=[sim, {
                                    'waypoints': [float(v) for v in r['waypoints']],
                                    'spawn': [float(v) for v in r['spawn']],
                                    'max_speed': float(nav['writer_speed']),
                                    'stop_dist': float(nav['stop_dist']), 'side_dist': float(nav['side_dist']),
                                    'park': [float(v) for v in r.get('park', [0, 0])] + [1.0 if 'park' in r else 0.0],
                                    'start_delay': 8.0 + 6.0 * i}]))
            actions.append(Node(package='living_map', executable='writer_rta', namespace=name,
                                output='screen', parameters=[sim, {
                                    'd_max': float(r.get('d_max', rta['d_max'])), 't_max': float(rta['t_max']),
                                    'strong_nodes': [float(v) for v in ona['strong_nodes']],
                                    'hmac_key': ona['hmac_key']}]))
            if detector == 'yolo':
                actions.append(Node(package='living_map', executable='yolo_detector', namespace=name,
                                    output='screen', parameters=[sim]))
            else:
                actions.append(Node(package='living_map', executable='event_detector_sim', namespace=name,
                                    output='screen', parameters=[sim, {
                                        'events': [float(v) for v in cfg['events']]}]))
        else:
            actions.append(Node(package='living_map', executable='executor', namespace=name,
                                output='screen', parameters=[sim, {
                                    'spawn': [float(v) for v in r['spawn']],
                                    'max_speed': float(nav['executor_speed']),
                                    'stop_dist': float(nav['stop_dist']),
                                    'side_dist': float(nav.get('executor_side_dist', nav['side_dist'])),
                                    'min_targets': int(LaunchConfiguration('min_targets').perform(context)),
                                    'briefing_timeout': float(LaunchConfiguration('briefing_timeout').perform(context))}]))

    actions.append(Node(package='living_map', executable='rfid_floor', output='screen',
                        parameters=[sim, {'robots': names}]))
    fire = [cfg['events'][i:i + 2] for i in range(0, len(cfg['events']), 3) if int(cfg['events'][i + 2]) == 2]
    actions.append(Node(package='living_map', executable='world_effects', output='screen',
                        parameters=[sim, {'fire_pos': [float(v) for v in (fire[0] if fire else [0, 0])],
                                          'extinguish_delay': 10.0}]))
    # cp_approval (poste de commandement) : l'ONA propose, le poste valide et publie /ona/mission
    cp_approval = LaunchConfiguration('cp_approval').perform(context) == 'true'
    actions.append(Node(package='living_map', executable='ona_gateway', output='screen',
                        remappings=[('/ona/mission', '/ona/mission_proposal')] if cp_approval else [],
                        parameters=[sim, {
                            'origin_lat': float(ona['origin_lat']), 'origin_lon': float(ona['origin_lon']),
                            'hmac_key': ona['hmac_key'], 'time_scale': float(ona['time_scale']),
                            'strong_nodes': [float(v) for v in ona['strong_nodes']]}]))
    return actions


def generate_launch_description():
    desc = get_package_share_directory('living_map_description')
    return LaunchDescription([
        DeclareLaunchArgument('gui', default_value='true'),
        DeclareLaunchArgument('cp_approval', default_value='true',
                              description='the Command Post validates the mission before the Executor leaves'),
        DeclareLaunchArgument('rviz', default_value='true'),
        DeclareLaunchArgument('detector', default_value='sim', description='sim | yolo'),
        DeclareLaunchArgument('use_mesh', default_value='true'),
        DeclareLaunchArgument('min_targets', default_value='2',
                              description='Executor enters once the briefing has this many targets'),
        DeclareLaunchArgument('briefing_timeout', default_value='180.0',
                              description='...or after this many seconds with what it has'),
        OpaqueFunction(function=setup),
        Node(package='rviz2', executable='rviz2', output='log', condition=IfCondition(LaunchConfiguration('rviz')),
             arguments=['-d', os.path.join(desc, 'rviz', 'living_map.rviz')],
             parameters=[{'use_sim_time': True}]),
    ])
