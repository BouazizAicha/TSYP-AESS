"""Simulated perception (placeholder for YOLOv8 + MLX90640 thermal).

Knows where the events are in the Gazebo world (config/mission.yaml) and fires an
Event when the robot sees one: distance < radius and inside the camera FOV.
Publishes the SAME contract as the future AI nodes: living_map_interfaces/Event on
`detections`. Swap with yolo_detector (detector:=yolo) without touching anything else.
"""
import math

import rclpy
from living_map_interfaces.msg import Event
from nav_msgs.msg import Odometry
from rclpy.node import Node
from rclpy.qos import qos_profile_sensor_data

from .common import wrap, yaw_from_quat

LABELS = {1: 'person', 2: 'thermal>150C', 3: 'standing_water'}
CONF = {1: 0.95, 2: 0.9, 3: 0.8}


class EventDetectorSim(Node):
    def __init__(self):
        super().__init__('event_detector')
        self.declare_parameter('events', [0.0, 0.0, 1.0])   # flat [x, y, code, ...]
        self.declare_parameter('radius', 1.3)
        self.declare_parameter('fov_deg', 140.0)   # detection only when the event is in front (+-70 deg)
        ev = list(self.get_parameter('events').value)
        self.events = [(ev[i], ev[i + 1], int(ev[i + 2])) for i in range(0, len(ev) - 2, 3)]
        self.radius = self.get_parameter('radius').value
        self.half_fov = math.radians(self.get_parameter('fov_deg').value) / 2
        self.seen = set()
        self.pub = self.create_publisher(Event, 'detections', 10)
        self.create_subscription(Odometry, 'ground_truth', self.on_truth, qos_profile_sensor_data)

    def on_truth(self, msg):
        p = msg.pose.pose
        yaw = yaw_from_quat(p.orientation)
        for i, (ex, ey, code) in enumerate(self.events):
            if i in self.seen:
                continue
            d = math.hypot(ex - p.position.x, ey - p.position.y)
            bearing = wrap(math.atan2(ey - p.position.y, ex - p.position.x) - yaw)
            if d < self.radius and abs(bearing) < self.half_fov:
                self.seen.add(i)
                e = Event()
                e.header.stamp = msg.header.stamp
                e.header.frame_id = 'camera_link'
                e.event_code, e.confidence, e.label = code, CONF[code], LABELS[code]
                e.range, e.bearing = float(d), float(bearing)
                self.pub.publish(e)
                self.get_logger().info(f'detected {LABELS[code]} at {d:.1f} m')


def main():
    rclpy.init()
    rclpy.spin(EventDetectorSim())


if __name__ == '__main__':
    main()
