"""Outside Network Area gateway (onsite edge compute).

- Receives tag bursts from Strong Nodes on /ona/uplink, verifies HMAC-SHA256.
- Merges them in a Grow-Only Set CRDT keyed by (writer_id, seq): idempotent, order-free.
- Frame translation local (x, y) -> WGS84 (equirectangular).
- Staleness Engine: PoD(t) = PoD0 * exp(-lambda t), sigma(t) = sigma0 (1 + k (1 - exp(-lambda t))).
- Publishes /ona/parsed_targets (JSON for the Command Post dashboard),
  /ona/mission (latched Mission Briefing pulled by the Executor), /ona/markers (RViz).
`time_scale` accelerates the decay for the demo (1.0 = real time).
"""
import json
import math

import rclpy
from living_map_interfaces.msg import Beacon
from rclpy.node import Node
from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy
from std_msgs.msg import String
from visualization_msgs.msg import Marker, MarkerArray

from .common import EVENT_NAMES, decay, event_type, event_vector, local_to_wgs84, pack_payload, sigma, verify

TARGET_COLORS = {1: (1.0, 0.1, 0.1), 2: (1.0, 0.85, 0.0), 3: (0.2, 0.5, 1.0)}


class OnaGateway(Node):
    def __init__(self):
        super().__init__('ona_gateway')
        p = self.declare_parameter
        p('hmac_key', 'tsyp14-living-map')
        p('origin_lat', 36.8992)
        p('origin_lon', 10.1897)
        p('time_scale', 30.0)
        p('half_life_human', 14400.0)
        p('half_life_fire', 1800.0)
        p('half_life_hazard', 900.0)
        p('rescout_threshold', 0.25)
        p('sigma0', 0.15)
        p('kappa', 4.0)
        p('strong_nodes', [0.0, 0.0])
        g = lambda n: self.get_parameter(n).value  # noqa: E731
        self.key, self.lat0, self.lon0 = g('hmac_key'), g('origin_lat'), g('origin_lon')
        self.scale, self.thr = g('time_scale'), g('rescout_threshold')
        self.hl = {1: g('half_life_human'), 2: g('half_life_fire'), 3: g('half_life_hazard')}
        self.sigma0, self.kappa = g('sigma0'), g('kappa')
        sn = list(g('strong_nodes'))
        self.strong_nodes = [(sn[i], sn[i + 1]) for i in range(0, len(sn) - 1, 2)]

        self.gset = {}            # (writer, seq) -> dict
        self.rejected = 0
        self.last_mission = ''
        latched = QoSProfile(depth=1, reliability=ReliabilityPolicy.RELIABLE,
                             durability=DurabilityPolicy.TRANSIENT_LOCAL)
        self.create_subscription(Beacon, '/ona/uplink', self.on_uplink, 50)
        self.targets_pub = self.create_publisher(String, '/ona/parsed_targets', 10)
        self.mission_pub = self.create_publisher(String, '/ona/mission', latched)
        self.marker_pub = self.create_publisher(MarkerArray, '/ona/markers', 10)
        self.create_timer(1.0, self.tick)
        self.get_logger().info(f'ONA gateway up, origin=({self.lat0}, {self.lon0}), time_scale={self.scale}')

    def now(self):
        return self.get_clock().now().nanoseconds * 1e-9

    def on_uplink(self, b):
        data = pack_payload(b)
        if not verify(data, bytes(b.hmac), self.key):
            self.rejected += 1
            self.get_logger().error(f'HMAC FAILED for {b.writer_id}#{b.seq}: packet dropped')
            return
        key = (b.writer_id, b.seq)
        if key in self.gset:
            return  # G-Set: duplicate is a no-op
        x, y = b.x_cm / 100.0, b.y_cm / 100.0              # where the tag lies
        etype = event_type(b.event_code)
        rng, direction = event_vector(b.event_code)
        ex, ey = x + rng * math.cos(direction), y + rng * math.sin(direction)   # where the event is
        lat, lon = local_to_wgs84(ex, ey, self.lat0, self.lon0)
        self.gset[key] = {'writer': b.writer_id, 'seq': b.seq, 'event_code': etype, 'range': rng, 'dir': direction,
                          'event': EVENT_NAMES.get(etype), 'x': x, 'y': y, 'ex': ex, 'ey': ey, 'lat': lat, 'lon': lon,
                          'timestamp': b.timestamp, 'pod0': b.pod, 'payload_hex': data.hex()}
        if etype in (1, 2, 3):
            self.get_logger().warn(f'NEW TARGET {EVENT_NAMES[etype]} from {b.writer_id}: tag ({x:.2f}, {y:.2f}), '
                                   f'event ({ex:.2f}, {ey:.2f}) -> GPS ({lat:.7f}, {lon:.7f})')

    def tick(self):
        now = self.now()
        targets, trails = [], {}
        for e in sorted(self.gset.values(), key=lambda e: (e['writer'], e['seq'])):
            trails.setdefault(e['writer'], []).append({'seq': e['seq'], 'x': e['x'], 'y': e['y']})
            if e['event_code'] not in (1, 2, 3):
                continue
            age = max(0.0, now - e['timestamp']) * self.scale
            hl = self.hl[e['event_code']]
            pod = decay(e['pod0'], hl, age)
            t = dict(e, age_s=age, pod=pod, sigma=sigma(self.sigma0, self.kappa, hl, age),
                     status='ACTIVE' if pod >= self.thr else 'RESCOUT')
            targets.append(t)
        payload = {'stamp': now, 'origin': [self.lat0, self.lon0], 'targets': targets,
                   'trails': trails, 'rejected_packets': self.rejected}
        self.targets_pub.publish(String(data=json.dumps(payload)))
        mission = json.dumps({'targets': [{k: t[k] for k in ('writer', 'seq', 'event_code', 'x', 'y', 'ex', 'ey',
                                                             'range', 'dir', 'pod', 'status')}
                                          for t in targets], 'trails': trails})
        if mission != self.last_mission and targets:
            self.last_mission = mission
            self.mission_pub.publish(String(data=mission))
        self.publish_markers(targets, trails)

    def publish_markers(self, targets, trails):
        arr = MarkerArray()
        mid = 0

        def mk(ns, typ):
            nonlocal mid
            m = Marker()
            m.header.frame_id = 'world'
            m.ns, m.id, m.type = ns, mid, typ
            m.pose.orientation.w = 1.0
            mid += 1
            return m

        for x, y in self.strong_nodes:
            m = mk('strong_nodes', Marker.CUBE)
            m.pose.position.x, m.pose.position.y, m.pose.position.z = x, y, 0.15
            m.scale.x = m.scale.y = m.scale.z = 0.3
            m.color.r, m.color.g, m.color.b, m.color.a = 0.6, 0.2, 1.0, 0.9
            arr.markers.append(m)
        from geometry_msgs.msg import Point
        for w, pts in trails.items():
            if len(pts) < 2:
                continue
            m = mk('trails', Marker.LINE_STRIP)
            m.scale.x = 0.05
            m.color.r, m.color.g, m.color.b, m.color.a = 0.9, 0.9, 0.9, 0.6
            m.points = [Point(x=p['x'], y=p['y'], z=0.05) for p in pts]
            arr.markers.append(m)
        for t in targets:
            c = TARGET_COLORS[t['event_code']]
            dot = mk('targets', Marker.SPHERE)
            dot.pose.position.x, dot.pose.position.y, dot.pose.position.z = t['ex'], t['ey'], 0.3
            dot.scale.x = dot.scale.y = dot.scale.z = 0.35
            dot.color.r, dot.color.g, dot.color.b, dot.color.a = c[0], c[1], c[2], 1.0
            ell = mk('uncertainty', Marker.CYLINDER)
            ell.pose.position.x, ell.pose.position.y, ell.pose.position.z = t['ex'], t['ey'], 0.01
            ell.scale.x = ell.scale.y = 2 * t['sigma']
            ell.scale.z = 0.02
            ell.color.r, ell.color.g, ell.color.b = c
            ell.color.a = max(0.08, 0.5 * t['pod'])
            txt = mk('labels', Marker.TEXT_VIEW_FACING)
            txt.pose.position.x, txt.pose.position.y, txt.pose.position.z = t['ex'], t['ey'], 0.9
            txt.scale.z = 0.3
            txt.color.r = txt.color.g = txt.color.b = txt.color.a = 1.0
            txt.text = f"{t['event']} PoD={t['pod']:.2f} {t['status']}"
            arr.markers += [dot, ell, txt]
        self.marker_pub.publish(arr)


def main():
    rclpy.init()
    rclpy.spin(OnaGateway())


if __name__ == '__main__':
    main()
