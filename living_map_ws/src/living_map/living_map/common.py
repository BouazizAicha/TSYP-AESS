"""Shared helpers: 16-byte CRDT payload, HMAC, WGS84, staleness math, reactive driving."""
import hashlib
import hmac
import math
import struct

from living_map_interfaces.msg import Beacon

EVENT_NAMES = {0: 'TRAIL', 1: 'HUMAN', 2: 'FIRE', 3: 'HAZARD', 4: 'CLEAR'}


# ---------------------------------------------------------------- event vector in event_code
# The tag is dropped where the WRITER stands (used for localisation). The 16-bit event_code
# also carries WHERE the event is from that tag: range (4 bits, 0.1 m) + direction (4 bits).
def encode_event(etype, rng=0.0, world_dir=0.0):
    r = max(0, min(15, int(round(rng / 0.1))))
    d = int(round((world_dir % (2 * math.pi)) / (2 * math.pi / 16))) % 16
    return (etype & 0xFF) | (r << 8) | (d << 12)


def event_type(code):
    return code & 0xFF


def event_vector(code):
    """-> (range_m, world_direction_rad)"""
    return ((code >> 8) & 0xF) * 0.1, ((code >> 12) & 0xF) * (2 * math.pi / 16)


def event_name(code):
    return EVENT_NAMES.get(code & 0xFF, str(code & 0xFF))
R_EARTH = 6378137.0


# ---------------------------------------------------------------- payload
# BIG-ENDIAN (network byte order), identical to decision_engine.py on the real robot,
# so the ESP32, the simulation and the ONA all read the same 16 bytes.
def _i24(v: int) -> bytes:
    v = max(-(1 << 23), min((1 << 23) - 1, int(v)))
    return v.to_bytes(3, 'big', signed=True)


def _from_i24(b: bytes) -> int:
    return int.from_bytes(b, 'big', signed=True)


def pack_payload(b: Beacon) -> bytes:
    """timestamp u32 | x_cm i24 | y_cm i24 | event u16 | pod f32  = 16 bytes, big-endian."""
    data = (struct.pack('>I', b.timestamp & 0xFFFFFFFF) + _i24(b.x_cm) + _i24(b.y_cm)
            + struct.pack('>Hf', b.event_code, b.pod))
    assert len(data) == 16
    return data


def unpack_payload(data: bytes) -> dict:
    ts, = struct.unpack('>I', data[0:4])
    ev, pod = struct.unpack('>Hf', data[10:16])
    return {'timestamp': ts, 'x_cm': _from_i24(data[4:7]), 'y_cm': _from_i24(data[7:10]),
            'event_code': ev, 'pod': pod}


def sign(data: bytes, key: str) -> bytes:
    return hmac.new(key.encode(), data, hashlib.sha256).digest()


def verify(data: bytes, sig: bytes, key: str) -> bool:
    return hmac.compare_digest(sign(data, key), bytes(sig))


# ---------------------------------------------------------------- geo / staleness
def local_to_wgs84(x, y, lat0, lon0):
    lat = lat0 + (y / R_EARTH) * 180.0 / math.pi
    lon = lon0 + (x / (R_EARTH * math.cos(math.radians(lat0)))) * 180.0 / math.pi
    return lat, lon


def decay(pod0, half_life_s, age_s):
    if half_life_s <= 0:
        return pod0
    lam = math.log(2) / half_life_s
    return pod0 * math.exp(-lam * age_s)


def sigma(sigma0, kappa, half_life_s, age_s):
    if half_life_s <= 0:
        return sigma0
    lam = math.log(2) / half_life_s
    return sigma0 * (1 + kappa * (1 - math.exp(-lam * age_s)))


# ---------------------------------------------------------------- geometry
def wrap(a):
    return math.atan2(math.sin(a), math.cos(a))


def yaw_from_quat(q):
    return math.atan2(2 * (q.w * q.z + q.x * q.y), 1 - 2 * (q.y * q.y + q.z * q.z))


def quat_from_yaw(yaw):
    return (0.0, 0.0, math.sin(yaw / 2), math.cos(yaw / 2))


def odom_to_world(ox, oy, oyaw, x0, y0, yaw0):
    """Robot odometry frame starts at its spawn pose (x0, y0, yaw0) in the ONA frame."""
    c, s = math.cos(yaw0), math.sin(yaw0)
    return x0 + c * ox - s * oy, y0 + s * ox + c * oy, wrap(oyaw + yaw0)


def sector_min(scan, a_min, a_max):
    """Min range in [a_min, a_max] (rad, robot frame). inf/nan -> range_max."""
    if scan is None:
        return float('inf')
    best = scan.range_max
    a = scan.angle_min
    for r in scan.ranges:
        if a_min <= a <= a_max and math.isfinite(r) and r >= scan.range_min:
            best = min(best, r)
        a += scan.angle_increment
    return best


class ReactiveDriver:
    """Go-to-point controller with LiDAR obstacle avoidance + stuck recovery (no map needed)."""

    def __init__(self, max_v=0.2, max_w=1.0, stop_dist=0.4, side_dist=0.25, stuck_time=5.0):
        self.max_v, self.max_w = max_v, max_w
        self.stop_dist, self.side_dist = stop_dist, side_dist
        self.stuck_time = stuck_time
        self.goal = None
        self.best = float('inf')
        self.best_t = None
        self.recover_until = 0.0
        self.recover_turn = 1.0
        self.recover_start = 0.0
        self.recoveries = 0            # recoveries for the current goal

    def command(self, x, y, yaw, gx, gy, scan, now):
        dx, dy = gx - x, gy - y
        dist = math.hypot(dx, dy)
        if self.goal != (gx, gy):
            self.goal, self.best, self.best_t = (gx, gy), dist, now
            self.recoveries = 0
        front = sector_min(scan, -0.45, 0.45)
        left = sector_min(scan, 0.45, 1.6)
        right = sector_min(scan, -1.6, -0.45)
        back = sector_min(scan, 2.6, 3.15) if scan is not None else 1.0
        back = min(back, sector_min(scan, -3.15, -2.6))

        # ---- stuck recovery: back up, then rotate towards the free side
        if now < self.recover_until:
            if now - self.recover_start < 1.5 and back > 0.3:
                return -0.08, 0.0
            return 0.0, self.recover_turn
        if dist < self.best - 0.08:
            self.best, self.best_t = dist, now
        elif now - self.best_t > self.stuck_time:
            self.recover_start, self.recover_until = now, now + 3.0
            self.recoveries += 1
            self.recover_turn = self.max_w if left > right else -self.max_w
            self.best, self.best_t = dist, now + 3.0
            return -0.08, 0.0

        err = wrap(math.atan2(dy, dx) - yaw)
        if front < self.stop_dist:
            return 0.0, (self.max_w if left > right else -self.max_w)
        v = self.max_v * max(0.0, math.cos(err)) * min(1.0, max(0.3, (front - self.stop_dist) / 0.6))
        w = max(-self.max_w, min(self.max_w, 1.8 * err))
        if left < self.side_dist:
            w -= 0.5 if left > 0.2 else 0.9      # pressed against a wall: turn away harder
        if right < self.side_dist:
            w += 0.5 if right > 0.2 else 0.9
        if abs(err) > 1.2:
            v = 0.0
        return v, w


# ---------------------------------------------------------------- gazebo visuals
def box_sdf(name, size, rgba):
    r, g, b, a = rgba
    return (f"<?xml version='1.0'?><sdf version='1.6'><model name='{name}'><static>true</static>"
            f"<link name='l'><visual name='v'><geometry><box><size>{size[0]} {size[1]} {size[2]}</size>"
            f"</box></geometry><material><ambient>{r} {g} {b} {a}</ambient><diffuse>{r} {g} {b} {a}</diffuse>"
            f"</material></visual></link></model></sdf>")


def sphere_sdf(name, r, rgba):
    c = f"{rgba[0]} {rgba[1]} {rgba[2]} {rgba[3]}"
    return (f"<?xml version='1.0'?><sdf version='1.6'><model name='{name}'><static>true</static>"
            f"<link name='l'><visual name='v'><geometry><sphere><radius>{r}</radius></sphere></geometry>"
            f"<material><ambient>{c}</ambient><diffuse>{c}</diffuse></material></visual></link></model></sdf>")


def spawn_xml(client, name, xml, x, y, z):
    from gazebo_msgs.srv import SpawnEntity
    if client is None or not client.service_is_ready():
        return
    req = SpawnEntity.Request()
    req.name, req.xml = name, xml
    req.initial_pose.position.x, req.initial_pose.position.y, req.initial_pose.position.z = float(x), float(y), float(z)
    client.call_async(req)


def spawn_box(node, client, name, x, y, z, size, rgba):
    """Fire-and-forget spawn of a visual-only box in Gazebo (no collision)."""
    from gazebo_msgs.srv import SpawnEntity
    if client is None or not client.service_is_ready():
        return
    req = SpawnEntity.Request()
    req.name = name
    req.xml = box_sdf(name, size, rgba)
    req.initial_pose.position.x = float(x)
    req.initial_pose.position.y = float(y)
    req.initial_pose.position.z = float(z)
    client.call_async(req)
