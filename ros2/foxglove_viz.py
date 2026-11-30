#!/usr/bin/env python3
"""Visualisation Foxglove côté ROS 2 : traduit les données de l'ONA en messages que Foxglove sait afficher.

Foxglove est l'outil de vérification et de débogage de la couche ROS 2 (le dashboard reste
l'interface du poste de commandement). Il complète le layout de la phase 1 (living_map_robot_health.json,
vue 3D et santé des robots) par une vue cartographique. Il écoute les topics de la phase 1 :
/ona/parsed_targets, /ona/beacons, /odom (Writer), /executor/odom, /executor/mission. Il publie :

  /viz/map                  foxglove_msgs/GeoJSON       cibles, ellipses d'incertitude, robots, route de mission
                                                        (panneau Map)
  /viz/robots/<id>/fix      sensor_msgs/NavSatFix       position GPS de chaque robot (panneau Map, suivi)
  /diagnostics              diagnostic_msgs/DiagnosticArray
                                                        une ligne par cible et par balise : OK = à jour,
                                                        WARN = vieillit, ERROR = perdue (panneau Diagnostics)

Il n'a besoin d'aucun secret : il ne lit que les topics ROS 2 locaux.
Prérequis : sudo apt install ros-humble-foxglove-msgs   (sans lui, /viz/map est désactivé)

Usage :
  source /opt/ros/humble/setup.bash
  python3 ros2/foxglove_viz.py
"""
from __future__ import annotations

import json
import math
import sys
import time
from pathlib import Path

import rclpy
from diagnostic_msgs.msg import DiagnosticArray, DiagnosticStatus, KeyValue
from nav_msgs.msg import Odometry
from rclpy.node import Node
from rclpy.qos import HistoryPolicy, QoSProfile, ReliabilityPolicy
from sensor_msgs.msg import NavSatFix, NavSatStatus
from std_msgs.msg import String

try:
    from foxglove_msgs.msg import GeoJSON
except ImportError:  # paquet ros-humble-foxglove-msgs absent
    GeoJSON = None

import bridge_core as core  # noqa: E402  (même conversion GPS <-> repère local que le bridge)

for _root in (Path(__file__).resolve().parent, Path(__file__).resolve().parent.parent):
    if (_root / "pycommon").is_dir():
        sys.path.insert(0, str(_root))
        break
from pycommon.env import load_config  # noqa: E402

TYPE_COLOR = {"victim": "#ff3838", "fire": "#ff8c00", "gas": "#fce83a", "structural": "#a4abb6",
              "hazard": "#ff8c00", "obstacle": "#a4abb6"}
ROBOT_COLOR = "#2dccff"


def ellipse_ring(lat: float, lon: float, sx: float, sy: float, orientation_deg: float, steps: int = 36):
    """Anneau GeoJSON (lon, lat) d'une ellipse 1 sigma. Mêmes hypothèses que le dashboard (dashboard/lib/geo.ts)."""
    m_lat = 111_320.0
    m_lon = 111_320.0 * math.cos(math.radians(lat))
    th = math.radians(orientation_deg)
    ring = []
    for i in range(steps + 1):
        t = 2 * math.pi * i / steps
        x, y = max(sx, 0.5) * math.cos(t), max(sy, 0.5) * math.sin(t)
        east = x * math.cos(th) - y * math.sin(th)
        north = x * math.sin(th) + y * math.cos(th)
        ring.append([lon + east / m_lon, lat + north / m_lat])
    return ring


class FoxgloveViz(Node):
    def __init__(self) -> None:
        super().__init__("foxglove_viz")
        self.cfg = load_config()
        self.targets: dict[str, dict] = {}
        self.robots: dict[str, dict] = {}
        self.mission: dict | None = None
        qos = QoSProfile(depth=50, reliability=ReliabilityPolicy.RELIABLE, history=HistoryPolicy.KEEP_LAST)
        self.create_subscription(String, "/ona/parsed_targets", self._on_targets, qos)
        self.create_subscription(String, "/ona/beacons", self._on_beacon, qos)
        self.create_subscription(Odometry, "/odom", lambda m: self._on_odom("writer", m), 10)
        self.create_subscription(Odometry, "/executor/odom", lambda m: self._on_odom("executor", m), 10)
        self.create_subscription(String, "/executor/mission", self._on_mission, qos)
        self.geo_pub = self.create_publisher(GeoJSON, "/viz/map", 10) if GeoJSON else None
        if not GeoJSON:
            self.get_logger().warning("foxglove_msgs absent : /viz/map désactivé (sudo apt install ros-humble-foxglove-msgs)")
        self.fix_pubs: dict[str, object] = {}
        self.diag_pub = self.create_publisher(DiagnosticArray, "/diagnostics", 10)
        self.create_timer(1.0, self._publish)
        self.get_logger().info("Visualisation Foxglove prête : /viz/map, /viz/robots/*/fix, /diagnostics")

    # ---------------------------------------------------------------- réception
    @staticmethod
    def _load(msg: String):
        try:
            return json.loads(msg.data)
        except (ValueError, TypeError):
            return None

    def _on_targets(self, msg: String) -> None:
        data = self._load(msg)
        for raw in data if isinstance(data, list) else [data]:
            res = core.convert_target(raw, time.time())
            if res:
                self._store(res[1], "target", raw if isinstance(raw, dict) else {})

    def _on_beacon(self, msg: String) -> None:
        raw = self._load(msg)
        res = core.convert_beacon(raw, time.time())
        if res:
            self._store(res[1], "beacon", raw)

    def _store(self, p: dict, kind: str, raw: dict) -> None:
        lat, lon = core.local_to_latlon(p["pos"]["x"], p["pos"]["y"])
        u = p.get("uncertainty", {})
        self.targets[p["id"]] = {
            "target_id": p["id"], "kind": kind, "event_type": raw.get("event_type") or p.get("eventType") or "?",
            "timestamp": core.parse_ts(p["ts"], time.time()), "latitude": lat, "longitude": lon,
            "confidence": p.get("confidence", self.cfg.get("beacons", {}).get("default_confidence", 0.9)),
            "sigma_x": u.get("sigmaX", 1.5), "sigma_y": u.get("sigmaY", 1.5), "orientation": u.get("angleDeg", 0.0),
            "beacon_id": p["id"] if kind == "beacon" else "", "info": p.get("info", ""),
        }

    def _on_odom(self, rid: str, msg) -> None:
        pos = msg.pose.pose.position
        lat, lon = core.local_to_latlon(pos.x, pos.y)
        self.robots[rid] = {"robot_id": rid, "latitude": lat, "longitude": lon, "timestamp": time.time(),
                            "state": "en mouvement"}

    def _on_mission(self, msg: String) -> None:
        m = self._load(msg)
        if isinstance(m, dict):
            self.mission = None if m.get("cancel") else m

    # ---------------------------------------------------------------- calculs
    def _freshness(self, etype: str, age: float, kind: str = "target") -> tuple[str, int]:
        t = self.cfg.get("beacons") if kind == "beacon" else self.cfg["event_types"].get(etype, self.cfg.get("default_type"))
        if age < t["live_s"]:
            return "à jour", DiagnosticStatus.OK
        if age < t["lost_s"]:
            return "vieillit", DiagnosticStatus.WARN
        return "perdue", DiagnosticStatus.ERROR

    def _publish(self) -> None:
        now = time.time()
        features, statuses = [], []
        for tid, t in sorted(self.targets.items()):
            etype = t.get("event_type", "?")
            tcfg = self.cfg["event_types"].get(etype, self.cfg.get("default_type", {}))
            age = max(0.0, now - float(t.get("timestamp", now)))
            fresh, level = self._freshness(etype, age, t["kind"])
            color = "#a4abb6" if level == DiagnosticStatus.ERROR else TYPE_COLOR.get(etype, "#ffffff")
            grow = min(self.cfg.get("sigma_max_m", 50), tcfg.get("sigma_growth_m_per_min", 1.0) * age / 60)
            label = tcfg.get("label", etype)
            lat, lon = float(t["latitude"]), float(t["longitude"])
            features.append({
                "type": "Feature",
                "geometry": {"type": "Polygon", "coordinates": [ellipse_ring(
                    lat, lon, float(t.get("sigma_x", 0)) + grow, float(t.get("sigma_y", 0)) + grow,
                    float(t.get("orientation", 0)))]},
                "properties": {"name": f"{tid} : incertitude 1σ",
                               "style": {"color": color, "weight": 1.5, "opacity": 0.8,
                                         "dashArray": "" if level == DiagnosticStatus.OK else "6 5"}},
            })
            features.append({
                "type": "Feature",
                "geometry": {"type": "Point", "coordinates": [lon, lat]},
                "properties": {"name": f"{tid} · {label} · {fresh}",
                               "style": {"color": color},
                               "metadata": {"confiance": str(t.get("confidence")), "beacon": str(t.get("beacon_id", "")),
                                            "age_s": f"{age:.0f}"}},
            })
            statuses.append(self._status(f"{'Balise' if t['kind'] == 'beacon' else 'Cible'} {tid}", tid, level,
                                         f"{label} · {fresh} · âge {age:.0f} s · confiance {t.get('confidence')}",
                                         {"latitude": lat, "longitude": lon, "beacon": t.get("beacon_id", ""),
                                          "sigma_m": max(float(t.get("sigma_x", 0)), float(t.get("sigma_y", 0)))}))

        rcfg = self.cfg["robots"]
        for rid, r in sorted(self.robots.items()):
            age = max(0.0, now - float(r.get("timestamp", now)))
            level = (DiagnosticStatus.OK if age < rcfg["live_s"] else
                     DiagnosticStatus.WARN if age < rcfg["lost_s"] else DiagnosticStatus.ERROR)
            lat, lon = float(r["latitude"]), float(r["longitude"])
            features.append({
                "type": "Feature", "geometry": {"type": "Point", "coordinates": [lon, lat]},
                "properties": {"name": f"Robot {rid} · {r.get('state', '')}", "style": {"color": ROBOT_COLOR}},
            })
            statuses.append(self._status(f"Robot {rid}", rid, level,
                                         f"{r.get('state', '')} · dernier message il y a {age:.0f} s",
                                         {"batterie": r.get("battery", ""), "prochaine_cible": r.get("next_target") or ""}))
            pub = self.fix_pubs.get(rid)
            if pub is None:
                pub = self.fix_pubs[rid] = self.create_publisher(NavSatFix, f"/viz/robots/{rid}/fix", 10)
            fix = NavSatFix()
            fix.header.stamp = self.get_clock().now().to_msg()
            fix.header.frame_id = rid
            fix.status.status = NavSatStatus.STATUS_FIX
            fix.latitude, fix.longitude, fix.altitude = lat, lon, 0.0
            fix.position_covariance_type = NavSatFix.COVARIANCE_TYPE_UNKNOWN
            pub.publish(fix)

        if self.mission and "executor" in self.robots and isinstance(self.mission.get("target"), dict):
            ex = self.robots["executor"]
            tlat, tlon = core.local_to_latlon(float(self.mission["target"]["x"]), float(self.mission["target"]["y"]))
            features.append({
                "type": "Feature",
                "geometry": {"type": "LineString", "coordinates": [[float(ex["longitude"]), float(ex["latitude"])], [tlon, tlat]]},
                "properties": {"name": f"Mission {self.mission.get('mission_id', '')}",
                               "style": {"color": ROBOT_COLOR, "weight": 2, "dashArray": "4 6"}},
            })

        if self.geo_pub is not None:
            self.geo_pub.publish(GeoJSON(geojson=json.dumps({"type": "FeatureCollection", "features": features})))
        arr = DiagnosticArray()
        arr.header.stamp = self.get_clock().now().to_msg()
        arr.status = statuses
        self.diag_pub.publish(arr)

    @staticmethod
    def _status(name: str, hw: str, level: int, message: str, values: dict) -> DiagnosticStatus:
        s = DiagnosticStatus()
        s.level = level
        s.name = name
        s.hardware_id = hw
        s.message = message
        s.values = [KeyValue(key=k, value=str(v)) for k, v in values.items()]
        return s


def main() -> None:
    rclpy.init()
    node = FoxgloveViz()
    try:
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    finally:
        node.destroy_node()
        rclpy.shutdown()


if __name__ == "__main__":
    main()
