"""Writer "AI planner": autonomous exploration through waypoints with LiDAR avoidance.

It only proposes velocities on `cmd_vel_nav`. The RTA (writer_rta) owns the real
`cmd_vel` and can preempt this planner at any time (Simplex architecture).
Localisation: the paper's Writers carry LiDAR + SLAM, so their pose is good. In
simulation this is emulated by Gazebo's odometry (world frame) + Gaussian noise
(`slam_noise`). Later: slam_toolbox + Nav2 / explore_lite, without touching the RTA.
"""
import math
import random

import rclpy
from geometry_msgs.msg import PoseStamped, Twist
from nav_msgs.msg import Odometry
from rclpy.node import Node
from rclpy.qos import qos_profile_sensor_data
from sensor_msgs.msg import LaserScan
from std_msgs.msg import Empty, String

from .common import ReactiveDriver, quat_from_yaw, yaw_from_quat


class WriterExplorer(Node):
    def __init__(self):
        super().__init__('writer_explorer')
        self.declare_parameter('waypoints', [0.0, 0.0])
        self.declare_parameter('spawn', [0.0, 0.0, 0.0])
        self.declare_parameter('max_speed', 0.35)
        self.declare_parameter('stop_dist', 0.4)
        self.declare_parameter('side_dist', 0.25)
        self.declare_parameter('goal_tolerance', 0.25)
        self.declare_parameter('slam_noise', 0.02)
        self.declare_parameter('return_home', True)
        self.declare_parameter('start_delay', 3.0)
        self.declare_parameter('park', [0.0, 0.0, 0.0])   # [x, y, enabled] parking spot after the mission

        wp = list(self.get_parameter('waypoints').value)
        self.waypoints = [(wp[i], wp[i + 1]) for i in range(0, len(wp) - 1, 2)]
        self.frontier_idx = len(self.waypoints) - 1   # deepest point -> frontier tag (junction)
        self.x0, self.y0, self.yaw0 = self.get_parameter('spawn').value
        if self.get_parameter('return_home').value:
            self.waypoints += list(reversed(self.waypoints[:-1])) + [(self.x0, self.y0)]
        px, py, en = self.get_parameter('park').value
        if en:
            self.waypoints.append((px, py))   # clear the entrance for the Executor
        self.tol = self.get_parameter('goal_tolerance').value
        g = lambda n: self.get_parameter(n).value  # noqa: E731
        self.driver = ReactiveDriver(max_v=g('max_speed'), stop_dist=g('stop_dist'), side_dist=g('side_dist'))
        self.noise = g('slam_noise')
        self.start_time = None
        self.delay = self.get_parameter('start_delay').value

        self.pose = None
        self.scan = None
        self.idx = 0
        self.done = False

        self.create_subscription(Odometry, 'odom', self.on_odom, qos_profile_sensor_data)
        self.create_subscription(LaserScan, 'scan', self.on_scan, qos_profile_sensor_data)
        self.cmd_pub = self.create_publisher(Twist, 'cmd_vel_nav', 10)
        self.pose_pub = self.create_publisher(PoseStamped, 'pose_estimate', 10)
        self.status_pub = self.create_publisher(String, 'explorer_status', 10)
        self.frontier_pub = self.create_publisher(Empty, 'force_drop', 10)
        self.create_timer(0.1, self.step)
        self.get_logger().info(f'{len(self.waypoints)} waypoints loaded')

    def on_scan(self, msg):
        self.scan = msg

    def on_odom(self, msg):
        p = msg.pose.pose
        n = self.noise
        self.pose = (p.position.x + random.gauss(0, n), p.position.y + random.gauss(0, n),
                     yaw_from_quat(p.orientation) + random.gauss(0, n))
        ps = PoseStamped()
        ps.header.stamp = msg.header.stamp
        ps.header.frame_id = 'world'
        ps.pose.position.x, ps.pose.position.y = self.pose[0], self.pose[1]
        q = quat_from_yaw(self.pose[2])
        ps.pose.orientation.x, ps.pose.orientation.y, ps.pose.orientation.z, ps.pose.orientation.w = q
        self.pose_pub.publish(ps)

    def step(self):
        now = self.get_clock().now().nanoseconds * 1e-9
        if self.start_time is None:
            self.start_time = now
        if self.pose is None or self.done or now - self.start_time < self.delay:
            return
        x, y, yaw = self.pose
        gx, gy = self.waypoints[self.idx]
        if math.hypot(gx - x, gy - y) < self.tol:
            if self.idx == self.frontier_idx:
                self.frontier_pub.publish(Empty())   # ask the RTA for a tag at the frontier
            self.idx += 1
            self.status_pub.publish(String(data=f'waypoint {self.idx}/{len(self.waypoints)}'))
            if self.idx >= len(self.waypoints):
                self.done = True
                self.cmd_pub.publish(Twist())
                self.get_logger().info('Exploration finished')
                self.status_pub.publish(String(data='DONE'))
                return
            gx, gy = self.waypoints[self.idx]
        v, w = self.driver.command(x, y, yaw, gx, gy, self.scan, now)
        t = Twist()
        t.linear.x, t.angular.z = v, w
        self.cmd_pub.publish(t)


def main():
    rclpy.init()
    rclpy.spin(WriterExplorer())


if __name__ == '__main__':
    main()
