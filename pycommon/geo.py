"""Repère local (m, x = est, y = nord, origine = point d'ancrage) <-> GPS.

Même formule que ros2/bridge_core.py et backend/src/geo.ts ; l'ancre vient de config/site.json.
"""
from __future__ import annotations

import json
import math
from datetime import datetime

from .env import ROOT

R_EARTH = 6378137.0
_site = json.loads((ROOT / "config" / "site.json").read_text(encoding="utf-8")) if (ROOT / "config" / "site.json").exists() else {}
ANCHOR_LAT = float(_site.get("anchor", {}).get("lat", 36.8065))
ANCHOR_LON = float(_site.get("anchor", {}).get("lon", 10.1815))


def local_to_latlon(x: float, y: float) -> tuple[float, float]:
    lat = ANCHOR_LAT + math.degrees(y / R_EARTH)
    lon = ANCHOR_LON + math.degrees(x / (R_EARTH * math.cos(math.radians(ANCHOR_LAT))))
    return lat, lon


def iso_to_epoch(value: str) -> float:
    return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()


def iso_utc(epoch: float) -> str:
    return datetime.utcfromtimestamp(epoch).isoformat(timespec="milliseconds") + "Z"
