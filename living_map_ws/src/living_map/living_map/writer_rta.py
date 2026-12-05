"""Writer Run-Time Assurance (Simplex) + beacon dropping + uplink burst.

Invariants (paper section VI):
  spatial  : distance since last drop  < d_max   (paper 10 m, demo 3 m)
  temporal : time since last drop      < t_max   (30 s)
  kinematic: v == 0 during the RFID write/verify cycle
Any detection on `detections` also forces a halt + event drop.

Pipeline: cmd_vel_nav (AI planner) --> [RTA gate] --> cmd_vel (wheels)
Drop    : publishes `rfid/write` (the physical tag) and `drop_rfid` (servo trigger, real robot)
Verify  : waits until the RFID floor reports the tag as readable (`rfid/read`)
Uplink  : buffered tags are burst to /ona/uplink only near a Strong Node (no direct link).
Later: port this node to BehaviorTree.CPP (C++) for the final RTA.
"""
import math

import rclpy
from geometry_msgs.msg import PoseStamped, Twist
from living_map_interfaces.msg import Beacon, Event
from nav_msgs.msg import Odometry
from rclpy.node import Node
from rclpy.qos import qos_profile_sensor_data
from std_msgs.msg import Empty, UInt32

from .common import encode_event, event_name, event_type, pack_payload, sign, yaw_from_quat

RUN, HALTING, WRITING = 'RUN', 'HALTING', 'WRITING'


class WriterRTA(Node):
    def __init__(self):
        super().__init__('writer_rta')
        self.declare_parameter('d_max', 1.5)
        self.declare_parameter('t_max', 30.0)
        self.declare_parameter('rate', 100.0)
        self.declare_parameter('stop_eps', 0.02)
        self.declare_parameter('verify_timeout', 2.0)
        self.declare_parameter('event_dedup_radius', 1.5)
        self.declare_parameter('strong_nodes', [0.0, 0.0])
        self.declare_parameter('uplink_radius', 1.0)
        self.declare_parameter('hmac_key', 'tsyp14-living-map')

        self.writer_id = self.get_namespace().strip('/') or 'writer'
        g = self.get_parameter
        self.d_max, self.t_max = g('d_max').value, g('t_max').value
        self.eps, self.verify_timeout = g('stop_eps').value, g('verify_timeout').value
        self.dedup = g('event_dedup_radius').value
        sn = list(g('strong_nodes').value)
        self.strong_nodes = [(sn[i], sn[i + 1]) for i in range(0, len(sn) - 1, 2)]
        self.uplink_r = g('uplink_radius').value
        self.key = g('hmac_key').value

        self.state = RUN
        self.nav_cmd, self.nav_cmd_t = Twist(), 0.0
        self.pose = None
        self.last_drop_pose = None    # spatial invariant = euclidean distance to the last tag (paper listing 1)
        self.speed = 0.0
        self.dist = 0.0
        self.t_last_drop = None
        self.seq = 0
        self.pending_events = []      # [(code, pod, label, range, bearing)]
        self.frontier = False
        self.yaw = 0.0
        self.reported_events = []     # [(code, x, y)]
        self.current = None           # beacon being written
        self.write_t = 0.0
        self.retries = 0
        self.uplink_buffer = []
        self.reason = ''

        self.create_subscription(Twist, 'cmd_vel_nav', self.on_nav, 10)
        self.create_subscription(PoseStamped, 'pose_estimate', self.on_pose, 10)
        self.create_subscription(Odometry, 'odom', self.on_odom, qos_profile_sensor_data)
        self.create_subscription(Event, 'detections', self.on_event, 10)
        self.create_subscription(Beacon, 'rfid/read', self.on_read, 10)
        self.create_subscription(Empty, 'force_drop', lambda m: setattr(self, 'frontier', True), 10)
        self.cmd_pub = self.create_publisher(Twist, 'cmd_vel', 10)
        self.write_pub = self.create_publisher(Beacon, 'rfid/write', 10)
        self.servo_pub = self.create_publisher(UInt32, 'drop_rfid', 10)
        self.uplink_pub = self.create_publisher(Beacon, '/ona/uplink', 50)
        self.create_timer(1.0 / g('rate').value, self.monitor)
        self.create_timer(0.2, self.try_uplink)
        self.get_logger().info(f'RTA armed: d_max={self.d_max} m, t_max={self.t_max} s')

    def now(self):
        return self.get_clock().now().nanoseconds * 1e-9

    # ------------------------------------------------------------ inputs
    def on_nav(self, msg):
        self.nav_cmd, self.nav_cmd_t = msg, self.now()

    def on_odom(self, msg):
        self.speed = abs(msg.twist.twist.linear.x) + abs(msg.twist.twist.angular.z) * 0.2

    def on_pose(self, msg):
        self.pose = (msg.pose.position.x, msg.pose.position.y)
        self.yaw = yaw_from_quat(msg.pose.orientation)
        if self.last_drop_pose is None:
            self.last_drop_pose = self.pose
        # NOT an integral of noisy poses (noise would add up): straight distance to last drop
        self.dist = math.hypot(self.pose[0] - self.last_drop_pose[0], self.pose[1] - self.last_drop_pose[1])

    def on_event(self, msg):
        if self.pose is None:
            return
        for code, ex, ey in self.reported_events:
            if code == msg.event_code and math.hypot(ex - self.pose[0], ey - self.pose[1]) < self.dedup:
                return
        if any(e[0] == msg.event_code for e in self.pending_events):
            return
        self.get_logger().warn(f'DETECTION {event_name(msg.event_code)} ({msg.label}, conf={msg.confidence:.2f}, '
                               f'{msg.range:.2f} m) -> forcing halt + event drop')
        self.pending_events.append((msg.event_code, msg.confidence, msg.label, msg.range, msg.bearing))

    def on_read(self, msg):
        if (self.state == WRITING and self.current is not None
                and msg.writer_id == self.writer_id and msg.seq == self.current.seq):
            self.get_logger().info(f'tag #{msg.seq} verified ({event_name(msg.event_code)}) '
                                   f'at ({msg.x_cm / 100:.2f}, {msg.y_cm / 100:.2f}) [{self.reason}]')
            self.uplink_buffer.append(self.current)
            if event_type(msg.event_code) in (1, 2, 3):
                self.reported_events.append((msg.event_code, self.pose[0], self.pose[1]))
            self.current = None
            self.last_drop_pose = self.pose
            self.dist = 0.0
            self.t_last_drop = self.now()
            self.state = RUN

    # ------------------------------------------------------------ RTA loop
    def monitor(self):
        now = self.now()
        if self.t_last_drop is None:
            self.t_last_drop = now
        if self.pose is None:
            self.cmd_pub.publish(Twist())
            return

        if self.state == RUN:
            reason = None
            if self.pending_events:
                reason = 'event'
            elif self.frontier:
                reason = 'frontier'
                self.frontier = False
            elif self.dist >= self.d_max:
                reason = f'spatial {self.dist:.1f}m'
            elif now - self.t_last_drop >= self.t_max:
                reason = f'temporal {now - self.t_last_drop:.0f}s'
            if reason:
                self.reason = reason
                self.state = HALTING       # preempt AI planner
            else:
                fresh = now - self.nav_cmd_t < 0.5
                self.cmd_pub.publish(self.nav_cmd if fresh else Twist())
                return

        self.cmd_pub.publish(Twist())     # v = 0 while halting / writing

        if self.state == HALTING and self.speed < self.eps:
            code, pod, _, rng, brg = self.pending_events.pop(0) if self.pending_events else (0, 1.0, '', 0.0, 0.0)
            code = encode_event(int(code), rng, self.yaw + brg) if code else 0
            b = Beacon()
            b.timestamp = int(now)
            b.x_cm, b.y_cm = int(round(self.pose[0] * 100)), int(round(self.pose[1] * 100))
            b.event_code, b.pod = int(code), float(pod)
            b.writer_id, b.seq = self.writer_id, self.seq
            self.seq += 1
            self.current, self.write_t, self.retries = b, now, 0
            self.servo_pub.publish(UInt32(data=b.seq))
            self.write_pub.publish(b)
            self.state = WRITING
        elif self.state == WRITING and now - self.write_t > self.verify_timeout:
            if self.retries < 2:
                self.retries += 1
                self.write_t = now
                self.write_pub.publish(self.current)
                self.get_logger().warn(f'tag #{self.current.seq} not verified, retry {self.retries}')
            else:
                self.get_logger().error(f'tag #{self.current.seq} write FAILED, resuming')
                self.current, self.state, self.t_last_drop, self.dist = None, RUN, now, 0.0
                self.last_drop_pose = self.pose

    # ------------------------------------------------------------ ONA uplink
    def try_uplink(self):
        if not self.uplink_buffer or self.pose is None:
            return
        near = [n for n in self.strong_nodes
                if math.hypot(n[0] - self.pose[0], n[1] - self.pose[1]) < self.uplink_r]
        if not near:
            return
        for b in self.uplink_buffer:
            b.hmac = list(sign(pack_payload(b), self.key))
            self.uplink_pub.publish(b)
        self.get_logger().info(f'BURST {len(self.uplink_buffer)} tags to Strong Node at {near[0]}')
        self.uplink_buffer = []


def main():
    rclpy.init()
    rclpy.spin(WriterRTA())


if __name__ == '__main__':
    main()
