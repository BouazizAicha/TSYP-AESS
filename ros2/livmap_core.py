"""
Phase 2 : intégration avec la simulation de l'équipe (living_map_ws : Gazebo, 2 Writers, 1 Executor).

Sans ROS (testable seul) :
  - OccupancyGrid : carte construite au fur et à mesure à partir des scans LiDAR des robots
    (grille d'occupation en log-odds, lancer de rayons). Aucun plan n'est fourni à l'avance.
  - convert_livmap() : traduit le JSON agrégé de living_map/ona_gateway.py (/ona/parsed_targets :
    {stamp, origin, targets, trails}) vers le contrat MQTT du poste de commandement.

Repère : celui de l'ONA (= monde Gazebo), en mètres, origine à l'entrée. L'odométrie des robots
est publiée dans ce repère (odometry_source = WORLD), donc pose et scans se combinent directement.
"""
from __future__ import annotations

import base64
import math
import re
import zlib
from datetime import datetime, timezone

import numpy as np

# --------------------------------------------------------------------------- carte LiDAR
L_FREE = -0.4        # log-odds : une cellule traversée par un rayon devient un peu plus « libre »
L_OCC = 0.85         # une cellule où le rayon s'arrête devient plus « occupée »
L_MIN, L_MAX = -4.0, 4.0
OCC_T, FREE_T = 0.6, -0.6   # seuils d'affichage : mur / libre / inconnu


class OccupancyGrid:
    """Grille d'occupation qui s'agrandit d'elle-même quand les robots découvrent de nouvelles zones."""

    def __init__(self, res: float = 0.05, max_cells: int = 1600, beam_step: int = 2):
        self.res = res
        self.max_cells = max_cells       # au plus max_cells x max_cells (80 m x 80 m à 5 cm)
        self.beam_step = beam_step       # 1 rayon sur 2 suffit (360 rayons par scan)
        self.reset()

    def reset(self) -> None:
        self.x0 = self.y0 = None         # coin bas-gauche (m) dans le repère ONA
        self.logodds = np.zeros((0, 0), dtype=np.float32)
        self.version = 0
        self.scans = 0

    # ---- géométrie
    def _ensure(self, xmin: float, ymin: float, xmax: float, ymax: float) -> None:
        pad = 2.0
        if self.x0 is None:
            self.x0, self.y0 = math.floor((xmin - pad) / self.res) * self.res, math.floor((ymin - pad) / self.res) * self.res
            w = int(math.ceil((xmax - self.x0 + pad) / self.res))
            h = int(math.ceil((ymax - self.y0 + pad) / self.res))
            self.logodds = np.zeros((min(h, self.max_cells), min(w, self.max_cells)), dtype=np.float32)
            return
        h, w = self.logodds.shape
        x1, y1 = self.x0 + w * self.res, self.y0 + h * self.res
        if xmin >= self.x0 and ymin >= self.y0 and xmax < x1 and ymax < y1:
            return
        nx0 = min(self.x0, math.floor((xmin - pad) / self.res) * self.res)
        ny0 = min(self.y0, math.floor((ymin - pad) / self.res) * self.res)
        nx1, ny1 = max(x1, xmax + pad), max(y1, ymax + pad)
        nw = min(int(math.ceil((nx1 - nx0) / self.res)), self.max_cells)
        nh = min(int(math.ceil((ny1 - ny0) / self.res)), self.max_cells)
        grown = np.zeros((nh, nw), dtype=np.float32)
        ox, oy = int(round((self.x0 - nx0) / self.res)), int(round((self.y0 - ny0) / self.res))
        hh, ww = min(h, nh - oy), min(w, nw - ox)
        if hh > 0 and ww > 0:
            grown[oy:oy + hh, ox:ox + ww] = self.logodds[:hh, :ww]
        self.logodds, self.x0, self.y0 = grown, nx0, ny0

    def integrate(self, px: float, py: float, yaw: float, ranges, angle_min: float, angle_inc: float,
                  range_min: float, range_max: float, sensor_dx: float = 0.0) -> bool:
        """Ajoute un scan pris depuis la pose (px, py, yaw) du robot. -> True si la carte a changé."""
        r = np.asarray(ranges, dtype=np.float32)[:: self.beam_step]
        n = r.size
        if n == 0:
            return False
        ang = angle_min + angle_inc * self.beam_step * np.arange(n, dtype=np.float32) + yaw
        sx, sy = px + sensor_dx * math.cos(yaw), py + sensor_dx * math.sin(yaw)   # position du LiDAR
        valid = np.isfinite(r) & (r >= range_min)
        hit = valid & (r < range_max * 0.98)                    # le rayon a touché un obstacle
        reach = np.where(valid, np.minimum(r, range_max), 0.0)  # sans écho : espace libre jusqu'à la portée
        if not valid.any():
            return False
        ex, ey = sx + reach * np.cos(ang), sy + reach * np.sin(ang)
        self._ensure(min(sx, ex[valid].min()), min(sy, ey[valid].min()), max(sx, ex[valid].max()), max(sy, ey[valid].max()))
        h, w = self.logodds.shape

        # Espace libre : points échantillonnés le long de chaque rayon (pas = 1/2 cellule)
        steps = np.maximum((reach / (self.res * 0.5)).astype(np.int32), 1)
        total = int(steps[valid].sum())
        if total > 0:
            idx = np.repeat(np.nonzero(valid)[0], steps[valid])
            frac = (np.arange(total) - np.repeat(np.cumsum(steps[valid]) - steps[valid], steps[valid])) / np.repeat(steps[valid], steps[valid])
            fr = frac * reach[idx]
            fx = ((sx + fr * np.cos(ang[idx]) - self.x0) / self.res).astype(np.int32)
            fy = ((sy + fr * np.sin(ang[idx]) - self.y0) / self.res).astype(np.int32)
            ok = (fx >= 0) & (fx < w) & (fy >= 0) & (fy < h)
            free = np.unique(fy[ok] * w + fx[ok])
            self.logodds.flat[free] += L_FREE
        # Obstacles : extrémité des rayons qui ont touché quelque chose
        hx = ((ex[hit] - self.x0) / self.res).astype(np.int32)
        hy = ((ey[hit] - self.y0) / self.res).astype(np.int32)
        ok = (hx >= 0) & (hx < w) & (hy >= 0) & (hy < h)
        occ = np.unique(hy[ok] * w + hx[ok])
        self.logodds.flat[occ] += L_OCC - L_FREE   # compense le « libre » ajouté au même endroit
        np.clip(self.logodds, L_MIN, L_MAX, out=self.logodds)
        self.version += 1
        self.scans += 1
        return True

    # ---- export
    def cells(self) -> np.ndarray:
        """0 = inconnu, 1 = libre, 2 = mur (uint8, ligne 0 = sud)."""
        out = np.zeros(self.logodds.shape, dtype=np.uint8)
        out[self.logodds <= FREE_T] = 1
        out[self.logodds >= OCC_T] = 2
        return out

    def to_message(self, ts: float) -> dict | None:
        if self.x0 is None:
            return None
        c = self.cells()
        h, w = c.shape
        return {
            'res': self.res, 'x0': round(self.x0, 3), 'y0': round(self.y0, 3), 'w': int(w), 'h': int(h),
            'encoding': 'u8-zlib-base64', 'data': base64.b64encode(zlib.compress(c.tobytes(), 6)).decode('ascii'),
            'scans': self.scans, 'ts': iso_utc(ts),
        }


# --------------------------------------------------------------------------- liaison radio (zéro radio à l'intérieur)
DEFAULT_STRONG_NODES = [(0.0, 0.0), (4.75, 2.5), (5.5, -2.5), (8.25, 0.0)]   # mission.yaml : ona.strong_nodes


def parse_nodes(text: str | None):
    """'x1,y1,x2,y2,...' -> [(x1, y1), ...] ; valeurs de mission.yaml par défaut."""
    if not text:
        return list(DEFAULT_STRONG_NODES)
    v = [float(x) for x in text.replace(';', ',').split(',') if x.strip()]
    return [(v[i], v[i + 1]) for i in range(0, len(v) - 1, 2)] or list(DEFAULT_STRONG_NODES)


class RadioContact:
    """
    Règle du challenge : aucune liaison radio dans la zone sinistrée. Un Writer ne parle à l'ONA que
    près d'un Strong Node (rayon uplink_radius de writer_rta, 1 m). L'Executor n'a aucune radio pendant
    sa mission : il ne reparle à l'ONA qu'à l'entrée (premier nœud, l'ONA elle-même).
    """

    def __init__(self, nodes, radius: float = 1.0, ona_radius: float = 3.0):
        self.nodes = list(nodes)
        self.radius = radius
        self.ona_radius = ona_radius   # l'ONA, à l'entrée, a une antenne plus puissante que les relais

    def in_contact(self, name: str, x: float, y: float) -> bool:
        if self.nodes and math.hypot(x - self.nodes[0][0], y - self.nodes[0][1]) < self.ona_radius:
            return True                # zone de l'entrée : à portée de l'ONA
        if name.startswith('executor'):
            return False               # l'Executor n'a pas de radio dans la zone
        return any(math.hypot(x - nx, y - ny) < self.radius for nx, ny in self.nodes[1:])


class ScanBuffer:
    """Scans gardés à bord du robot tant qu'il est hors de portée ; vidés d'un coup au prochain relais."""

    def __init__(self, max_scans: int = 3000):
        self.max = max_scans
        self.items = {}

    def add(self, name: str, scan: tuple) -> None:
        q = self.items.setdefault(name, [])
        q.append(scan)
        if len(q) > self.max:
            del q[: len(q) - self.max]

    def flush(self, name: str) -> list:
        return self.items.pop(name, [])

    def pending(self, name: str) -> int:
        return len(self.items.get(name, []))

    def clear(self) -> None:
        self.items.clear()


def briefing_order(mission: dict, priority=(2, 1)) -> list:
    """
    Briefing remis par l'ONA à l'Executor (/ona/mission) -> identifiants des cibles dans l'ordre où
    l'Executor va les traiter. Même règle que living_map/executor.py : cibles ACTIVE pour lesquelles il
    emporte quelque chose (1 blessé : kit médical, 2 feu : balle extinctrice), d'abord par priorité
    (feu avant blessé), puis par confiance décroissante. Le poste ne fait qu'afficher : il ne décide rien.
    """
    if not isinstance(mission, dict) or not isinstance(mission.get('targets'), list):
        return []
    rank = {c: i for i, c in enumerate(priority)}
    active = [t for t in mission['targets'] if isinstance(t, dict) and t.get('status') == 'ACTIVE'
              and int(_f(t.get('event_code'), 0) or 0) in (1, 2)]
    active.sort(key=lambda t: (rank.get(int(_f(t.get('event_code'), 0) or 0), 99), -(_f(t.get('pod'), 0.0) or 0.0)))
    out = []
    for t in active:
        writer = _ID.sub('', str(t.get('writer', 'w')))[:32] or 'w'
        out.append(f"{EVENT_TYPES[int(_f(t.get('event_code'), 0))]}-{writer}-{int(_f(t.get('seq'), 0) or 0)}")
    return out


# --------------------------------------------------------------------------- living_map_ws -> contrat MQTT
EVENT_TYPES = {1: 'victim', 2: 'fire', 3: 'hazard'}
EVENT_SEVERITY = {1: 'critical', 2: 'critical', 3: 'warn'}
_ID = re.compile(r'[^A-Za-z0-9_.:-]')


def iso_utc(ts: float) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).isoformat(timespec='milliseconds').replace('+00:00', 'Z')


def _f(v, default=None):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return default
    return f if math.isfinite(f) else default


def is_livmap(raw) -> bool:
    """Le JSON agrégé de ona_gateway.py (une liste de cibles + les traces) ?"""
    return isinstance(raw, dict) and isinstance(raw.get('targets'), list) and 'stamp' in raw


def convert_livmap(raw: dict, now_wall: float, sigma_m: float = 0.3):
    """
    -> (cibles [(topic, payload)], traces {writer: [[x, y], ...]}, origine [lat, lon] | None)

    Horodatage : les tags portent l'heure de la simulation (use_sim_time). On garde leur âge réel :
    ts = maintenant - (stamp - timestamp), donc le poste fait vieillir l'information correctement.
    """
    stamp = _f(raw.get('stamp'), 0.0)
    targets = []
    for t in raw.get('targets', []):
        if not isinstance(t, dict):
            continue
        code = int(_f(t.get('event_code'), 0) or 0)
        if code not in EVENT_TYPES:
            continue
        x, y = _f(t.get('ex'), _f(t.get('x'))), _f(t.get('ey'), _f(t.get('y')))
        if x is None or y is None:
            continue
        writer = _ID.sub('', str(t.get('writer', 'w')))[:32] or 'w'
        seq = int(_f(t.get('seq'), 0) or 0)
        age = max(0.0, stamp - (_f(t.get('timestamp'), stamp) or stamp))
        tid = f'{EVENT_TYPES[code]}-{writer}-{seq}'
        ona_age = _f(t.get('age_s'))
        scale = (ona_age / age) if (ona_age is not None and age > 0.5) else None
        payload = {
            'id': tid, 'pos': {'x': round(x, 3), 'y': round(y, 3)}, 'theta': 0.0,
            'ts': iso_utc(now_wall - age),
            'confidence': min(1.0, max(0.0, _f(t.get('pod0'), _f(t.get('pod'), 0.5)))),
            'source': 'ona', 'status': 'tracked', 'eventType': EVENT_TYPES[code],
            'severity': EVENT_SEVERITY[code],
            'uncertainty': {'sigmaX': sigma_m, 'sigmaY': sigma_m, 'angleDeg': 0.0},
            'ref': {'writer': writer, 'seq': seq},
        }
        # Vieillissement calculé par l'ONA (Staleness Engine) : c'est la référence, la même que l'Executor reçoit
        if _f(t.get('pod')) is not None:
            payload['staleness'] = {
                'pod': round(min(1.0, max(0.0, _f(t.get('pod')))), 4),
                'sigma': round(max(0.0, _f(t.get('sigma'), sigma_m)), 3),
                'status': 'RESCOUT' if t.get('status') == 'RESCOUT' else 'ACTIVE',
                'ageS': round(ona_age if ona_age is not None else age, 1),
                'timeScale': round(scale, 2) if scale else 1.0,
            }
            payload['uncertainty']['sigmaX'] = payload['uncertainty']['sigmaY'] = payload['staleness']['sigma']
        targets.append((f'targets/{tid}', payload))
    trails = {}
    if isinstance(raw.get('trails'), dict):
        for w, pts in raw['trails'].items():
            wid = _ID.sub('', str(w))[:32]
            if not wid or not isinstance(pts, list):
                continue
            clean = []
            for p in pts[-500:]:
                if isinstance(p, dict):
                    px, py = _f(p.get('x')), _f(p.get('y'))
                    if px is not None and py is not None:
                        clean.append([round(px, 2), round(py, 2)])
            trails[wid] = clean
    origin = None
    o = raw.get('origin')
    if isinstance(o, (list, tuple)) and len(o) == 2:
        lat, lon = _f(o[0]), _f(o[1])
        if lat is not None and lon is not None and -90 <= lat <= 90 and -180 <= lon <= 180:
            origin = [lat, lon]
    return targets, trails, origin
