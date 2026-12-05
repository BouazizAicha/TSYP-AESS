"""Executor robot: Mission Briefing pull -> sever link -> navigate on the stigmergic mesh.

1. BRIEFING : subscribes once to the latched /ona/mission (ONA pull), then destroys the
               subscription = connection severed. Inside the zone it only uses its own
               odometry + the RFID tags it physically reads.
2. NAVIGATE : builds a graph of the physical tags (consecutive tags of a Writer are linked,
               tags of different Writers closer than `link_radius` are linked = junctions),
               then Dijkstra from the nearest tag to the target tag.
               Odometry is deliberately corrupted (scale + heading drift) to emulate
               wheel slip in rubble.
3. CORRECT  : each tag read = pose prior. Position error is blended in over
               `correction_window` s (no teleport), heading fixed from 2 consecutive tags.
               Also published on `pose_prior` (PoseWithCovarianceStamped) for Nav2 AMCL later.
4. APPROACH : the event tag also carries the event vector (range + direction in event_code):
               from the tag the Executor drives to `standoff` m of the victim / fire
               (stops earlier if the LiDAR sees it closer).
5. DELIVER  : medical kit (HUMAN) / AFO fire ball (FIRE). RESCOUT hazards are skipped.
"""
import heapq
import json
import math

import rclpy
from gazebo_msgs.srv import SpawnEntity
from geometry_msgs.msg import Point, PoseStamped, PoseWithCovarianceStamped, Twist
from living_map_interfaces.msg import Beacon
from nav_msgs.msg import Odometry
from rclpy.node import Node
from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy, qos_profile_sensor_data
from sensor_msgs.msg import LaserScan
from std_msgs.msg import Float32, String
from visualization_msgs.msg import Marker, MarkerArray

from .common import EVENT_NAMES, ReactiveDriver, quat_from_yaw, sector_min, spawn_box, spawn_xml, sphere_sdf, wrap

PAYLOAD = {1: 'MEDICAL_KIT', 2: 'AFO_FIRE_BALL'}


class Executor(Node):
    def __init__(self):
        super().__init__('executor')
        p = self.declare_parameter
        p('spawn', [0.0, 0.0, 0.0])
        p('max_speed', 0.3)
        p('stop_dist', 0.4)
        p('side_dist', 0.25)
        p('goal_tolerance', 0.1)    # drive OVER the tags so the floor antenna reads them
        p('odom_scale_error', 1.02)
        p('yaw_drift_per_m', 0.01)
        p('correction_window', 2.0)
        p('min_targets', 2)
        p('priority', [2, 1])          # FIRE first (expanding hazard near the victim), then HUMAN
        p('link_radius', 2.0)          # < 2.4 m = distance between tags on both sides of the centre wall
        p('briefing_settle', 4.0)
        p('junction_wait', 30.0)       # wait up to this long for a link between the targets that avoids the entrance     # once enough targets are known, wait this long for the last tags
        p('standoff_human', 0.55)
        p('standoff_fire', 0.65)
        p('max_recoveries', 2)          # stuck twice on the same tag -> go to the next one
        p('approach_timeout', 20.0)
        p('target_timeout', 90.0)      # whatever happens, deploy after this long on one target
        p('home_link_radius', 2.5)     # the entrance (ONA side) is a known free node of the graph
        p('briefing_timeout', 180.0)
        g = lambda n: self.get_parameter(n).value  # noqa: E731
        x0, y0, yaw0 = g('spawn')
        self.est = [x0, y0, yaw0]
        self.home = (x0, y0)
        self.scale_err, self.yaw_drift = g('odom_scale_error'), g('yaw_drift_per_m')
        self.window, self.tol = g('correction_window'), g('goal_tolerance')
        self.min_targets, self.brief_timeout = g('min_targets'), g('briefing_timeout')
        self.priority = list(g('priority'))
        self.link_r = g('link_radius')
        self.home_link_r = g('home_link_radius')
        self.settle = g('briefing_settle')
        self.junction_wait = g('junction_wait')
        self.latest_mission = None
        self.t_ready = None
        self.standoff = {1: g('standoff_human'), 2: g('standoff_fire')}
        self.approach = None
        self.max_recov = g('max_recoveries')
        self.approach_timeout = g('approach_timeout')
        self.approach_t = 0.0
        self.target_timeout = g('target_timeout')
        self.target_t = 0.0
        self.driver = ReactiveDriver(max_v=g('max_speed'), stop_dist=g('stop_dist'), side_dist=g('side_dist'))

        self.state = 'WAIT_BRIEFING'
        self.mission = None
        self.queue = []            # targets to serve
        self.waypoints = []
        self.target = None
        self.scan = None
        self.truth = None
        self.last_odom_t = None
        self.pending = [0.0, 0.0, 0.0]
        self.last_tag = None       # (tag_xy, est_xy_after_correction)
        self.deliver_t = 0.0
        self.t0 = None
        self.travelled = 0.0

        latched = QoSProfile(depth=1, reliability=ReliabilityPolicy.RELIABLE,
                             durability=DurabilityPolicy.TRANSIENT_LOCAL)
        self.brief_sub = self.create_subscription(String, '/ona/mission', self.on_mission, latched)
        self.create_subscription(Odometry, 'odom', self.on_odom, qos_profile_sensor_data)
        self.create_subscription(LaserScan, 'scan', lambda m: setattr(self, 'scan', m), qos_profile_sensor_data)
        self.create_subscription(Beacon, 'rfid/read', self.on_tag, 10)
        # ground truth is used ONLY to measure the drift error (evaluation), never for control
        self.create_subscription(Odometry, 'ground_truth', self.on_truth, qos_profile_sensor_data)
        self.cmd_pub = self.create_publisher(Twist, 'cmd_vel', 10)
        self.pose_pub = self.create_publisher(PoseStamped, 'estimated_pose', 10)
        self.prior_pub = self.create_publisher(PoseWithCovarianceStamped, 'pose_prior', 10)
        self.err_pub = self.create_publisher(Float32, 'drift_error', 10)
        self.status_pub = self.create_publisher(String, 'status', 10)
        self.payload_pub = self.create_publisher(String, 'payload_drop', 10)
        self.marker_pub = self.create_publisher(MarkerArray, 'markers', 10)
        self.spawn_cli = self.create_client(SpawnEntity, '/spawn_entity')
        self.create_timer(0.1, self.step)
        self.get_logger().info('Executor waiting for Mission Briefing from the ONA...')

    def now(self):
        return self.get_clock().now().nanoseconds * 1e-9

    # ------------------------------------------------------------ briefing
    def on_mission(self, msg):
        if self.state == 'WAIT_BRIEFING':
            self.latest_mission = json.loads(msg.data)

    def check_briefing(self, now):
        m = self.latest_mission
        if m is None:
            return
        active = [t for t in m['targets'] if t['status'] == 'ACTIVE' and t['event_code'] in PAYLOAD]
        waited = now - self.t0
        if not active or (len(active) < self.min_targets and waited < self.brief_timeout):
            return
        if self.t_ready is None:
            self.t_ready = now
            self.get_logger().info(f'{len(active)} target(s) known, collecting the last tags for {self.settle:.0f} s...')
        if now - self.t_ready < self.settle:
            return
        if len(active) > 1 and now - self.t_ready < self.junction_wait and not self.targets_linked(m, active):
            if not getattr(self, '_junction_logged', False):
                self._junction_logged = True
                self.get_logger().info(f'targets known but only linked through the entrance: waiting up to '
                                       f'{self.junction_wait:.0f} s for the junction tags...')
            return
        self.mission = m
        for t in m['targets']:
            if t['status'] == 'RESCOUT':
                self.get_logger().warn(f"{EVENT_NAMES[t['event_code']]} at ({t['x']:.1f},{t['y']:.1f}) "
                                       f"is stale (PoD={t['pod']:.2f}) -> RE-SCOUT directive, skipped")
        rank = {c: i for i, c in enumerate(self.priority)}
        self.queue = sorted(active, key=lambda t: (rank.get(t['event_code'], 99), -t['pod']))
        order = {tuple(o): i for i, o in enumerate(m.get('cp_order') or [])}
        if order:   # ordre validé par l'opérateur au poste de commandement
            self.queue = sorted(active, key=lambda t: order.get((t['writer'], t['seq']), 99))
        self.build_graph()
        self.destroy_subscription(self.brief_sub)
        self.get_logger().warn(f'BRIEFING received: {len(self.queue)} target(s) '
                               f"[{', '.join(EVENT_NAMES[t['event_code']] for t in self.queue)}]. "
                               f'Connection SEVERED. Entering zero-radio zone.')
        self.next_target()

    def targets_linked(self, m, active):
        """True if all target tags are connected WITHOUT going through the entrance node."""
        saved = getattr(self, 'mission', None)
        self.mission = m
        self.build_graph(log=False)
        self.mission = saved
        goals = [(t['writer'], t['seq']) for t in active if (t['writer'], t['seq']) in self.nodes]
        if len(goals) < 2:
            return False
        seen, stack = {goals[0]}, [goals[0]]
        while stack:
            u = stack.pop()
            for v, _ in self.adj[u]:
                if v not in seen and v != ('home', 0):
                    seen.add(v)
                    stack.append(v)
        return all(gl in seen for gl in goals)

    def build_graph(self, log=True):
        """Nodes = tags known from the briefing. Edges = physical breadcrumb continuity."""
        self.nodes = {}
        for w, pts in self.mission['trails'].items():
            for p in pts:
                self.nodes[(w, p['seq'])] = (p['x'], p['y'])
        self.adj = {k: [] for k in self.nodes}

        def link(a, b):
            d = math.dist(self.nodes[a], self.nodes[b])
            self.adj[a].append((b, d))
            self.adj[b].append((a, d))
        for w, pts in self.mission['trails'].items():
            seqs = sorted(p['seq'] for p in pts)
            for s1, s2 in zip(seqs, seqs[1:]):
                link((w, s1), (w, s2))
        keys = list(self.nodes)
        for i, a in enumerate(keys):
            for b in keys[i + 1:]:
                if a[0] != b[0] and math.dist(self.nodes[a], self.nodes[b]) < self.link_r:
                    link(a, b)
        home = ('home', 0)
        self.nodes[home] = self.home
        self.adj[home] = []
        for k in keys:
            if math.dist(self.nodes[k], self.home) < self.home_link_r:
                link(home, k)
        n_edges = sum(len(v) for v in self.adj.values()) // 2
        if log:
            self.get_logger().info(f'tag graph: {len(self.nodes)} tags, {n_edges} links')

    def shortest_path(self, start, goal):
        dist, prev, pq = {start: 0.0}, {}, [(0.0, start)]
        while pq:
            d, u = heapq.heappop(pq)
            if u == goal:
                break
            if d > dist.get(u, 1e9):
                continue
            for v, w in self.adj[u]:
                if d + w < dist.get(v, 1e9):
                    dist[v], prev[v] = d + w, u
                    heapq.heappush(pq, (d + w, v))
        if goal not in dist:
            return None
        path = [goal]
        while path[-1] != start:
            path.append(prev[path[-1]])
        return list(reversed(path))

    def next_target(self):
        if not self.queue:
            self.state = 'DONE'
            start = min(self.nodes, key=lambda k: math.dist(self.nodes[k], self.est[:2]))
            path = self.shortest_path(start, ('home', 0))
            self.waypoints = ([self.nodes[k] for k in path] if path else []) + [self.home]
            self.get_logger().warn('All targets served, returning to entrance along the tags')
            return
        self.target = self.queue.pop(0)
        goal = (self.target['writer'], self.target['seq'])
        if goal not in self.nodes:
            self.nodes[goal] = (self.target['x'], self.target['y'])
            self.adj[goal] = []
        # goal = the EVENT tag: the Writer stood there WITH line of sight to the event,
        # so approaching from it is guaranteed to face the victim / fire.
        start = min(self.nodes, key=lambda k: math.dist(self.nodes[k], self.est[:2]))
        path = self.shortest_path(start, goal)
        if path is None:
            self.get_logger().error('no tag path to target, going straight (dead-reckoning fallback)')
            path = [goal]
        self.waypoints = [self.nodes[k] for k in path]
        self.state = 'NAVIGATE'
        self.target_t = self.now()
        self.get_logger().warn(f"-> target {EVENT_NAMES[self.target['event_code']]} "
                               f"({self.target['x']:.1f},{self.target['y']:.1f}) via {len(path)} tags: "
                               + ' > '.join(f'{w}#{q}' for w, q in path))

    # ------------------------------------------------------------ localisation
    def on_odom(self, msg):
        t = msg.header.stamp.sec + msg.header.stamp.nanosec * 1e-9
        if self.last_odom_t is None:
            self.last_odom_t = t
            return
        dt = max(0.0, min(0.2, t - self.last_odom_t))
        self.last_odom_t = t
        v, w = msg.twist.twist.linear.x, msg.twist.twist.angular.z
        # corrupted dead reckoning (wheel slip emulation)
        self.est[2] = wrap(self.est[2] + w * dt + self.yaw_drift * abs(v) * dt)
        self.est[0] += self.scale_err * v * math.cos(self.est[2]) * dt
        self.est[1] += self.scale_err * v * math.sin(self.est[2]) * dt
        self.travelled += abs(v) * dt
        # smooth pose-prior injection (no teleport)
        a = min(1.0, 3.0 * dt / self.window)
        for k in range(3):
            d = self.pending[k] * a
            self.est[k] += d
            self.pending[k] -= d
        self.est[2] = wrap(self.est[2])

    def on_tag(self, b):
        tx, ty = b.x_cm / 100.0, b.y_cm / 100.0
        ex, ey = self.est[0] + self.pending[0], self.est[1] + self.pending[1]
        err = math.hypot(tx - ex, ty - ey)
        dyaw = 0.0
        if self.last_tag is not None:
            (px, py), (qx, qy) = self.last_tag
            if math.hypot(tx - px, ty - py) > 1.0 and math.hypot(ex - qx, ey - qy) > 1.0:
                dyaw = wrap(math.atan2(ty - py, tx - px) - math.atan2(ey - qy, ex - qx))
                if abs(dyaw) > 0.5:
                    dyaw = 0.0
        self.pending[0] += tx - ex
        self.pending[1] += ty - ey
        self.pending[2] += 0.8 * dyaw
        self.last_tag = ((tx, ty), (tx, ty))
        self.get_logger().info(f'TAG {b.writer_id}#{b.seq} [{EVENT_NAMES.get(b.event_code)}] read: '
                               f'pose prior ({tx:.2f},{ty:.2f}), correcting {err:.2f} m, {math.degrees(dyaw):.1f} deg')
        pr = PoseWithCovarianceStamped()
        pr.header.stamp = self.get_clock().now().to_msg()
        pr.header.frame_id = 'world'
        pr.pose.pose.position.x, pr.pose.pose.position.y = tx, ty
        q = quat_from_yaw(self.est[2] + self.pending[2])
        pr.pose.pose.orientation.z, pr.pose.pose.orientation.w = q[2], q[3]
        cov = [0.0] * 36
        cov[0] = cov[7] = 0.05
        cov[35] = 0.1
        pr.pose.covariance = cov
        self.prior_pub.publish(pr)

    def on_truth(self, msg):
        p = msg.pose.pose.position
        self.truth = (p.x, p.y)

    # ------------------------------------------------------------ control loop
    def step(self):
        now = self.now()
        if self.t0 is None:
            self.t0 = now
        self.publish_pose()
        if self.state == 'WAIT_BRIEFING':
            self.cmd_pub.publish(Twist())
            self.check_briefing(now)
            return
        if self.state == 'DELIVER':
            self.cmd_pub.publish(Twist())
            if now - self.deliver_t > 3.0:
                self.next_target()
            return
        if self.state == 'APPROACH':
            ax, ay = self.approach
            front = sector_min(self.scan, -0.35, 0.35)
            ex, ey = self.event_pos()
            facing = abs(wrap(math.atan2(ey - self.est[1], ex - self.est[0]) - self.est[2])) < 0.5
            timeout = now - self.approach_t > self.approach_timeout or self.driver.recoveries >= self.max_recov
            if timeout:
                self.get_logger().warn('approach blocked: deploying from here')
            if timeout or math.hypot(ax - self.est[0], ay - self.est[1]) < 0.1 or \
                    (facing and front < self.driver.stop_dist + 0.05):
                self.cmd_pub.publish(Twist())
                self.deliver()
                return
            v, w = self.driver.command(self.est[0], self.est[1], self.est[2], ax, ay, self.scan, now)
            t = Twist()
            t.linear.x, t.angular.z = min(v, 0.15), w
            self.cmd_pub.publish(t)
            return
        if not self.waypoints:
            self.cmd_pub.publish(Twist())
            if self.state == 'NAVIGATE':
                self.start_approach()
            elif self.state == 'DONE':
                self.state = 'FINISHED'
                self.get_logger().warn('Mission complete.')
            return
        x, y, yaw = self.est
        gx, gy = self.waypoints[0]
        if math.hypot(gx - x, gy - y) < self.tol:
            self.waypoints.pop(0)
            return
        if self.state == 'NAVIGATE' and now - self.target_t > self.target_timeout:
            self.get_logger().warn('target watchdog: too long on this target, deploying from here')
            self.waypoints = []
            self.cmd_pub.publish(Twist())
            self.deliver()
            return
        if self.driver.recoveries >= self.max_recov:
            if len(self.waypoints) > 1:
                self.get_logger().warn(f'stuck near tag ({gx:.2f},{gy:.2f}): skipping it, heading to the next one')
                self.waypoints.pop(0)
                self.driver.goal = None
                return
            if self.state == 'NAVIGATE':   # stuck on the LAST tag (the event tag): close enough, approach now
                self.get_logger().warn('stuck near the event tag: starting the approach from here')
                self.waypoints = []
                self.driver.goal = None
                self.cmd_pub.publish(Twist())
                self.start_approach()
                return
            if self.state == 'DONE':       # cannot reach the exact entrance point: good enough
                self.waypoints = []
                return
        v, w = self.driver.command(x, y, yaw, gx, gy, self.scan, now)
        t = Twist()
        t.linear.x, t.angular.z = v, w
        self.cmd_pub.publish(t)

    def event_pos(self):
        t = self.target
        return t.get('ex', t['x']), t.get('ey', t['y'])

    def start_approach(self):
        ex, ey = self.event_pos()
        d = math.hypot(ex - self.est[0], ey - self.est[1])
        s = self.standoff.get(self.target['event_code'], 0.6)
        if d <= s:
            self.deliver()
            return
        self.approach = (ex - s * (ex - self.est[0]) / d, ey - s * (ey - self.est[1]) / d)
        self.state = 'APPROACH'
        self.approach_t = self.now()
        self.get_logger().warn(f"at event tag, approaching {EVENT_NAMES[self.target['event_code']]} "
                               f"at ({ex:.2f},{ey:.2f}) -> stop at {s} m")

    def deliver(self):
        code = self.target['event_code']
        item = PAYLOAD[code]
        self.state, self.deliver_t = 'DELIVER', self.now()
        ex, ey = self.event_pos()
        d = max(1e-3, math.hypot(ex - self.est[0], ey - self.est[1]))
        ux, uy = (ex - self.est[0]) / d, (ey - self.est[1]) / d
        name = f"payload_{item.lower()}_{self.target['seq']}"
        # drop it in the free space between the robot and the event (visible, not inside the model)
        clear = 0.38 if code == 2 else 0.32
        k = max(0.25, min(d - clear, 0.6))
        px, py = self.est[0] + k * ux, self.est[1] + k * uy
        if code == 2:   # AFO fire-extinguisher ball rolled to the fire
            spawn_xml(self.spawn_cli, name, sphere_sdf(name, 0.08, (0.9, 0.05, 0.05, 1.0)), px, py, 0.08)
        else:           # medical kit placed next to the victim
            spawn_box(self, self.spawn_cli, name, px, py, 0.06, (0.26, 0.18, 0.12), (0.97, 0.97, 0.97, 1.0))
            spawn_box(self, self.spawn_cli, name + '_h', px, py, 0.121, (0.16, 0.05, 0.004), (0.9, 0.0, 0.0, 1.0))
            spawn_box(self, self.spawn_cli, name + '_v', px, py, 0.121, (0.05, 0.13, 0.004), (0.9, 0.0, 0.0, 1.0))
        self.payload_pub.publish(String(data=json.dumps({'item': item, 'event': EVENT_NAMES[code],
                                                         'x': px, 'y': py})))
        self.get_logger().warn(f'*** {item} DEPLOYED for {EVENT_NAMES[code]} at ({px:.2f},{py:.2f}) ***')

    def publish_pose(self):
        ps = PoseStamped()
        ps.header.stamp = self.get_clock().now().to_msg()
        ps.header.frame_id = 'world'
        ps.pose.position.x, ps.pose.position.y = self.est[0], self.est[1]
        q = quat_from_yaw(self.est[2])
        ps.pose.orientation.z, ps.pose.orientation.w = q[2], q[3]
        self.pose_pub.publish(ps)
        if self.truth:
            self.err_pub.publish(Float32(data=math.hypot(self.truth[0] - self.est[0], self.truth[1] - self.est[1])))
        self.status_pub.publish(String(data=self.state))
        arr = MarkerArray()
        m = Marker()
        m.header.frame_id = 'world'
        m.ns, m.id, m.type = 'plan', 0, Marker.LINE_STRIP
        m.pose.orientation.w = 1.0
        m.scale.x = 0.06
        m.color.r, m.color.g, m.color.b, m.color.a = 0.1, 1.0, 0.3, 0.9
        m.points = [Point(x=self.est[0], y=self.est[1], z=0.1)] + [Point(x=a, y=b, z=0.1) for a, b in self.waypoints]
        if len(m.points) < 2:
            m.action = Marker.DELETE
        arr.markers.append(m)
        self.marker_pub.publish(arr)


def main():
    rclpy.init()
    rclpy.spin(Executor())


if __name__ == '__main__':
    main()
