"""Scénario simulé côté MQTT (sans ROS 2) : un bâtiment effondré près de Tunis.

Publie exactement le contrat de la phase 1 (docs/ona-contract.md), comme ros2/ros_mqtt_bridge.py :
  targets/<id>   cibles suivies (feu, gaz, victimes qui bougent), avec incertitude
  beacons/<id>   balises déposées par le Writer (lieu fixe, information horodatée au dépôt)
  events/<id>    événements (dépôt de balise, Writer en panne)
  robots/<id>    position et état du Writer et de l'Executor
  missions/<id>  avancement des missions de l'Executor
  ona/heartbeat  battement de cœur de l'ONA
Positions en mètres dans le repère local (x = est, y = nord, origine = entrée), horodatages ISO UTC.
Pour la démo complète avec ROS 2, utilisez plutôt le conteneur ros (docker compose).
"""
from __future__ import annotations

import math
import random
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from pycommon.geo import iso_utc  # noqa: E402

EVENT_KIND = {"victim": "victim", "fire": "hazard", "gas": "hazard", "structural": "hazard"}
SEVERITY = {"victim": "critical", "fire": "critical", "gas": "warn", "structural": "warn"}


@dataclass
class Spec:
    id: str
    kind: str                      # "target" ou "beacon"
    event_type: str
    x: float
    y: float
    appear_at: float
    every_s: float | None          # cibles : période de mise à jour
    confidence: float
    sigma: tuple[float, float]
    orientation: float
    info: str = ""
    drift: tuple[float, float] = (0.0, 0.0)
    sigma_growth: float = 0.0
    last_sent: float = field(default=-1e9)
    deposited_at: float | None = None
    seq: int = 0


WRITER_PATH = [(0, 0), (10, 10), (12, 18), (25, 20), (26, 28), (30, 30), (45, 10), (50, 30), (20, 35), (5, 5)]


class Scenario:
    def __init__(self, kill_writer_at: float = 60, executor_at: float = 75, seed: int = 7):
        self.rng = random.Random(seed)
        self.kill_writer_at = kill_writer_at
        self.executor_at = executor_at
        self.heartbeat_seq = 0
        self.last_heartbeat = -1e9
        self.last_robot = -1e9
        self.last_beacons = -1e9
        self.glitch_done = False
        self.kill_announced = False
        self.executor_pos = (0.0, 0.0)
        self.route: list[dict] = []          # étapes restantes du plan : {id, pos, mission_id}
        self.mission_n = 1
        self.executor_state = "idle"
        self.pending: list[tuple[str, dict]] = []
        self.specs = [
            Spec("T-01", "target", "victim", 12, 18, 3, 5, 0.87, (3.0, 2.0), 30),
            Spec("F-01", "target", "fire", 30, 22, 8, 3, 0.92, (5.0, 4.0), 0, drift=(0.03, 0.0), sigma_growth=0.04),
            Spec("G-01", "target", "gas", 40, 8, 12, 4, 0.75, (6.0, 3.0), 60, drift=(0.10, 0.08), sigma_growth=0.05),
            Spec("T-02", "target", "victim", 26, 28, 18, 5, 0.80, (3.5, 2.5), 0),
            Spec("B-05", "beacon", "victim", 50, 30, 25, None, 0.45, (1.5, 1.5), 0, info="victime inconsciente, accès par le laboratoire"),
            Spec("B-06", "beacon", "structural", 20, 35, 35, None, 0.95, (1.5, 1.5), 0, info="plafond effondré, ne pas passer"),
        ]

    # ------------------------------------------------------------------ helpers
    def _pos(self, s: Spec, t: float) -> tuple[float, float]:
        dt_ = max(0.0, t - s.appear_at)
        return s.x + s.drift[0] * dt_, s.y + s.drift[1] * dt_

    @staticmethod
    def _along(path: list[tuple[float, float]], dist: float) -> tuple[float, float]:
        for (x1, y1), (x2, y2) in zip(path, path[1:]):
            seg = math.hypot(x2 - x1, y2 - y1)
            if dist <= seg:
                r = dist / seg if seg else 0
                return x1 + (x2 - x1) * r, y1 + (y2 - y1) * r
            dist -= seg
        return path[-1]

    def _mission(self, step: dict, status: str, now: float) -> tuple[str, dict]:
        return f"missions/{step['mission_id']}", {
            "id": step["mission_id"], "targetRobot": "executor", "objective": f"Inspect {step['id']}",
            "target": {"beaconId": step.get("beaconId"), "pos": step["pos"]}, "status": status,
            "updatedAt": iso_utc(now), "ts": iso_utc(now),
        }

    # ------------------------------------------------------------------ commandes reçues du poste
    def receive_command(self, cmd: dict) -> None:
        payload = cmd.get("payload") or {}
        action = payload.get("action")
        now = time.time()
        if action == "assign-plan":
            for step in self.route:
                self.pending.append(self._mission(step, "cancelled", now))
            self.route = []
            for it in payload.get("items", []):
                if not isinstance(it, dict) or not isinstance(it.get("pos"), dict):
                    continue
                step = {"id": it.get("id"), "beaconId": it.get("beaconId"),
                        "pos": {"x": float(it["pos"]["x"]), "y": float(it["pos"]["y"])},
                        "mission_id": f"M-{self.mission_n}"}
                self.mission_n += 1
                self.route.append(step)
                self.pending.append(self._mission(step, "pending", now))
            if self.route:
                self.pending.append(self._mission(self.route[0], "active", now))
                self.executor_state = "moving"
        elif action == "cancel-mission":
            for step in self.route:
                self.pending.append(self._mission(step, "cancelled", now))
            self.route = []
            self.executor_state = "idle"

    def _move_executor(self, dt_: float, now: float) -> None:
        if not self.route:
            return
        step = self.route[0]
        tx, ty = step["pos"]["x"], step["pos"]["y"]
        x, y = self.executor_pos
        d = math.hypot(tx - x, ty - y)
        v = 0.8 * dt_
        if d <= max(v, 1.5):
            self.pending.append(self._mission(step, "done", now))
            self.route.pop(0)
            if self.route:
                self.pending.append(self._mission(self.route[0], "active", now))
            else:
                self.executor_state = "idle"
        else:
            self.executor_pos = (x + (tx - x) / d * v, y + (ty - y) / d * v)

    # ------------------------------------------------------------------ pas de simulation
    def step(self, t: float, dt_: float) -> list[tuple[str, dict]]:
        now = time.time()
        out: list[tuple[str, dict]] = self.pending
        self.pending = []

        if t - self.last_heartbeat >= 1.0:
            self.last_heartbeat = t
            self.heartbeat_seq += 1
            out.append(("ona/heartbeat", {"timestamp": now, "seq": self.heartbeat_seq, "source": "ona"}))

        republish_beacons = t - self.last_beacons >= 5.0
        if republish_beacons:
            self.last_beacons = t
        for s in self.specs:
            if t < s.appear_at:
                continue
            x, y = self._pos(s, t)
            if s.kind == "beacon":
                first = s.deposited_at is None
                if first:
                    s.deposited_at = now
                    out.append((f"events/beacon-{s.id}-{int(now * 1000)}", {
                        "id": f"beacon-{s.id}-{int(now * 1000)}", "type": EVENT_KIND[s.event_type],
                        "pos": {"x": round(x, 3), "y": round(y, 3)}, "severity": SEVERITY[s.event_type],
                        "source": "writer", "ts": iso_utc(now),
                        "note": f"{EVENT_KIND[s.event_type]} marked by beacon {s.id}: {s.info}",
                    }))
                if first or republish_beacons:
                    out.append((f"beacons/{s.id}", {
                        "id": s.id, "pos": {"x": round(x, 3), "y": round(y, 3)}, "info": s.info,
                        "source": "writer", "ts": iso_utc(s.deposited_at), "status": "active",
                        "eventType": s.event_type, "severity": SEVERITY[s.event_type],
                    }))
                continue
            if s.seq and t - s.last_sent < (s.every_s or 1e9):
                continue
            s.last_sent = t
            s.seq += 1
            x += self.rng.gauss(0, 0.3)
            y += self.rng.gauss(0, 0.3)
            if s.id == "T-01" and t >= 40 and not self.glitch_done:
                x += 80  # capteur défaillant : saut de position impossible, l'IA doit le signaler
                self.glitch_done = True
            grow = s.sigma_growth * (t - s.appear_at)
            out.append((f"targets/{s.id}", {
                "id": s.id, "pos": {"x": round(x, 3), "y": round(y, 3)}, "theta": 0.0, "ts": iso_utc(now),
                "confidence": round(min(1.0, max(0.0, s.confidence + self.rng.gauss(0, 0.02))), 3),
                "source": "ona", "status": "tracked",
                "uncertainty": {"sigmaX": round(s.sigma[0] + grow, 2), "sigmaY": round(s.sigma[1] + grow, 2),
                                "angleDeg": s.orientation},
                "eventType": s.event_type,
            }))

        if t - self.last_robot >= 1.0:
            self.last_robot = t
            if self.kill_writer_at <= 0 or t < self.kill_writer_at:
                wx, wy = self._along(WRITER_PATH, 0.9 * t)
                out.append(("robots/writer", {
                    "id": "writer", "pos": {"x": round(wx, 3), "y": round(wy, 3)}, "theta": 0.0,
                    "batteryPct": round(max(5.0, 95 - t / 4), 1), "state": "exploring", "source": "writer",
                    "ts": iso_utc(now),
                }))
            elif not self.kill_announced:
                self.kill_announced = True
                wx, wy = self._along(WRITER_PATH, 0.9 * self.kill_writer_at)
                out.append((f"events/node-down-{int(now * 1000)}", {
                    "id": f"node-down-{int(now * 1000)}", "type": "system", "severity": "critical",
                    "pos": {"x": round(wx, 3), "y": round(wy, 3)}, "source": "writer", "ts": iso_utc(now),
                    "note": "Writer node down: ALL topics silent -> software crash (not a sensor)",
                }))
            if self.executor_at > 0 and t >= self.executor_at:
                self._move_executor(1.0, now)
                ex, ey = self.executor_pos
                out.append(("robots/executor", {
                    "id": "executor", "pos": {"x": round(ex, 3), "y": round(ey, 3)}, "theta": 0.0,
                    "batteryPct": 100.0, "state": self.executor_state, "source": "executor", "ts": iso_utc(now),
                }))
        return out
