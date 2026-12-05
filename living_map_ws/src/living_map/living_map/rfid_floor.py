"""Simulated PHYSICAL world for passive RFID tags (the stigmergic memory).

- A tag written by a robot lands at the robot's TRUE position (ground truth),
  but its CONTENT is what the robot believed (its estimate).
- Any alive robot whose antenna passes within `read_radius` of a tag reads it
  (published on /<robot>/rfid/read). No radio between robots: only the floor.
- Tags persist even if the writer is deleted ("robots die, the map survives").
On the real system this node disappears: the UHF reader driver publishes rfid/read.
"""
import math

import rclpy
from gazebo_msgs.srv import SpawnEntity
from living_map_interfaces.msg import Beacon
from nav_msgs.msg import Odometry
from rclpy.node import Node
from rclpy.qos import qos_profile_sensor_data
from visualization_msgs.msg import Marker, MarkerArray

from .common import event_name, event_type, spawn_box

COLORS = {0: (1.0, 0.55, 0.0), 1: (1.0, 0.1, 0.1), 2: (1.0, 0.85, 0.0), 3: (0.2, 0.5, 1.0), 4: (0.2, 1.0, 0.2)}


class RfidFloor(Node):
    def __init__(self):
        super().__init__('rfid_floor')
        self.declare_parameter('robots', ['writer1', 'writer2', 'executor'])
        self.declare_parameter('read_radius', 0.3)
        self.declare_parameter('spawn_in_gazebo', True)
        # Gazebo shows only these event tags (1 HUMAN, 2 FIRE). The other tags (trail, hazard) still
        # exist on the floor and are read by the Executor: they are just not drawn (passive stickers).
        self.declare_parameter('visible_types', [1, 2])
        self.robots = list(self.get_parameter('robots').value)
        self.visible = set(int(v) for v in self.get_parameter('visible_types').value)
        self.read_r = self.get_parameter('read_radius').value
        self.truth = {}          # robot -> (x, y, t)
        self.tags = []           # [(beacon, true_x, true_y)]
        self.in_range = set()    # (robot, writer_id, seq)
        self.read_pubs = {}
        for r in self.robots:
            self.create_subscription(Odometry, f'/{r}/ground_truth',
                                     lambda m, r=r: self.on_truth(r, m), qos_profile_sensor_data)
            self.create_subscription(Beacon, f'/{r}/rfid/write', lambda m, r=r: self.on_write(r, m), 10)
            self.read_pubs[r] = self.create_publisher(Beacon, f'/{r}/rfid/read', 10)
        self.marker_pub = self.create_publisher(MarkerArray, '/rfid/floor_markers', 10)
        self.spawn_cli = (self.create_client(SpawnEntity, '/spawn_entity')
                          if self.get_parameter('spawn_in_gazebo').value else None)
        self.create_timer(0.1, self.read_loop)
        self.create_timer(1.0, self.publish_markers)

    def now(self):
        return self.get_clock().now().nanoseconds * 1e-9

    def on_truth(self, robot, msg):
        p = msg.pose.pose.position
        self.truth[robot] = (p.x, p.y, self.now())

    def on_write(self, robot, b):
        if robot not in self.truth:
            return
        if any(t[0].writer_id == b.writer_id and t[0].seq == b.seq for t in self.tags):
            return  # retry of an already dropped tag
        tx, ty, _ = self.truth[robot]
        self.tags.append((b, tx, ty))
        name = f'tag_{b.writer_id}_{b.seq}'
        if event_type(b.event_code) in self.visible:
            spawn_box(self, self.spawn_cli, name, tx, ty, 0.03, (0.2, 0.2, 0.06),
                      COLORS.get(event_type(b.event_code), (1, 1, 1)) + (1.0,))
        self.get_logger().info(f'{name} dropped [{event_name(b.event_code)}] true=({tx:.2f},{ty:.2f}) '
                               f'written=({b.x_cm / 100:.2f},{b.y_cm / 100:.2f})')

    def read_loop(self):
        now = self.now()
        for r, (rx, ry, t) in self.truth.items():
            if now - t > 2.0:
                continue  # robot is dead / deleted
            for b, tx, ty in self.tags:
                key = (r, b.writer_id, b.seq)
                if math.hypot(tx - rx, ty - ry) <= self.read_r:
                    if key not in self.in_range:
                        self.in_range.add(key)
                        self.read_pubs[r].publish(b)
                else:
                    self.in_range.discard(key)

    def publish_markers(self):
        arr = MarkerArray()
        for i, (b, tx, ty) in enumerate(self.tags):
            m = Marker()
            m.header.frame_id = 'world'
            m.ns, m.id, m.type = 'tags', i, Marker.CUBE
            m.pose.position.x, m.pose.position.y, m.pose.position.z = tx, ty, 0.02
            m.pose.orientation.w = 1.0
            m.scale.x = m.scale.y = 0.18
            m.scale.z = 0.04
            c = COLORS.get(event_type(b.event_code), (1, 1, 1))
            m.color.r, m.color.g, m.color.b, m.color.a = c[0], c[1], c[2], 1.0
            arr.markers.append(m)
        self.marker_pub.publish(arr)


def main():
    rclpy.init()
    rclpy.spin(RfidFloor())


if __name__ == '__main__':
    main()
