"""AI perception = the REAL Writer brain running in the simulation.

camera/image_raw -> YOLOv8 (team model best.pt: human, fire, smoke, water)
                 -> DecisionEngine (decision_engine.py, identical to the robot: confidence
                    thresholds, box size, 3-of-5 frames confirmation, de-duplication)
                 -> living_map_interfaces/Event on `detections` (same contract as the sim detector)
Range to the event = LiDAR distance in the direction of the bounding box (bearing from the image).

Launch:  ros2 launch living_map sim.launch.py detector:=yolo
Needs:   pip3 install ultralytics
Note: the model was trained on real photos; the simple Gazebo shapes may not be recognised.
Test it on the real camera or with realistic Gazebo models.
"""
import math
import os

import numpy as np
import rclpy
from ament_index_python.packages import get_package_share_directory
from geometry_msgs.msg import PoseStamped
from living_map_interfaces.msg import Event
from rclpy.node import Node
from rclpy.qos import qos_profile_sensor_data
from sensor_msgs.msg import Image, LaserScan

from .decision_engine import DecisionEngine, Detection


class YoloDetector(Node):
    def __init__(self):
        super().__init__('event_detector')
        default_w = os.path.join(get_package_share_directory('living_map'), 'models', 'best.pt')
        self.declare_parameter('weights', default_w)
        self.declare_parameter('imgsz', 640)
        self.declare_parameter('min_period', 0.2)      # s between two inferences (sim time)
        self.declare_parameter('camera_hfov', 1.2)     # rad, same as the URDF camera
        self.declare_parameter('device', '')           # '' = auto, 'cpu' to force CPU
        g = lambda n: self.get_parameter(n).value  # noqa: E731
        self.imgsz, self.period, self.hfov = g('imgsz'), g('min_period'), g('camera_hfov')
        self.device = g('device') or None
        self.engine = DecisionEngine()
        self.pose_cm = (0.0, 0.0)
        self.scan = None
        self.last = -1e9
        try:
            from ultralytics import YOLO
            self.model = YOLO(g('weights'), task='detect')
            self.get_logger().info(f"YOLO loaded: {g('weights')} classes={self.model.names}")
        except Exception as e:  # noqa: BLE001
            self.model = None
            self.get_logger().error(f'YOLO not available ({e}). Install it with: pip3 install ultralytics')
        self.pub = self.create_publisher(Event, 'detections', 10)
        self.create_subscription(Image, 'camera/image_raw', self.on_image, qos_profile_sensor_data)
        self.create_subscription(PoseStamped, 'pose_estimate', self.on_pose, 10)
        self.create_subscription(LaserScan, 'scan', lambda m: setattr(self, 'scan', m), qos_profile_sensor_data)

    def on_pose(self, msg):
        self.pose_cm = (msg.pose.position.x * 100.0, msg.pose.position.y * 100.0)

    def lidar_range(self, bearing):
        """Median LiDAR range within +-3 deg of the bearing (m), 0 if unknown."""
        s = self.scan
        if s is None:
            return 0.0
        vals = []
        for i, r in enumerate(s.ranges):
            a = s.angle_min + i * s.angle_increment
            if abs(math.atan2(math.sin(a - bearing), math.cos(a - bearing))) < math.radians(3) \
                    and math.isfinite(r) and r >= s.range_min:
                vals.append(r)
        return float(np.median(vals)) if vals else 0.0

    def on_image(self, msg):
        now = self.get_clock().now().nanoseconds * 1e-9
        if self.model is None or now - self.last < self.period:
            return
        self.last = now
        img = np.frombuffer(msg.data, dtype=np.uint8).reshape(msg.height, msg.width, -1)
        if msg.encoding == 'rgb8':
            img = np.ascontiguousarray(img[:, :, ::-1])       # -> BGR like cv2 frames on the robot
        res = self.model.predict(img, imgsz=self.imgsz, conf=0.25, verbose=False, device=self.device)[0]
        names = self.model.names
        dets = [Detection(names[int(b.cls)], float(b.conf), tuple(b.xyxy[0].tolist())) for b in res.boxes]
        action = self.engine.step(dets, msg.height * msg.width, self.pose_cm, now=now)
        if action is None:
            return
        box = max((d for d in dets if d.cls == action.cls), key=lambda d: d.conf, default=None)
        bearing = 0.0
        if box is not None:
            cx = (box.xyxy[0] + box.xyxy[2]) / 2.0 / msg.width
            bearing = (0.5 - cx) * self.hfov                   # + = left, like ROS
        e = Event()
        e.header = msg.header
        e.event_code, e.confidence, e.label = int(action.event_code), float(action.pod), action.cls
        e.bearing = float(bearing)
        e.range = min(1.5, self.lidar_range(bearing))         # event vector holds up to 1.5 m
        self.pub.publish(e)
        self.get_logger().warn(f'AI DECISION {action.cls} PoD={action.pod:.2f} '
                               f'range={e.range:.2f} m bearing={math.degrees(bearing):.0f} deg | {action.reason}')


def main():
    rclpy.init()
    rclpy.spin(YoloDetector())


if __name__ == '__main__':
    main()
