"""Moteur d'aide à la décision du poste de commandement : règles explicables.

Trois fonctions :
  1. un score de priorité par cible (0 à 100), décomposé en contributions lisibles ;
  2. une proposition de mission pour l'Executor (ordre de visite des victimes) ;
  3. le signalement des données incohérentes (saut de position, horodatage suspect).

Pourquoi des règles et pas un modèle appris : nous n'avons pas de données réelles pour
entraîner un modèle, et chaque score doit pouvoir s'expliquer exactement. La somme des
contributions affichées EST le score (principe « exactitude de l'explication », NIST IR 8312).
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

REQUIRED = ("target_id", "event_type", "timestamp", "latitude", "longitude", "confidence")


def distance_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    k = 111_320.0
    dx = (lon2 - lon1) * k * math.cos(math.radians((lat1 + lat2) / 2))
    dy = (lat2 - lat1) * k
    return math.hypot(dx, dy)


@dataclass
class Report:
    target_id: str
    event_type: str
    timestamp: float
    lat: float
    lon: float
    confidence: float
    sigma: float
    kind: str = "target"      # "target" (cible suivie) ou "beacon" (balise déposée par le Writer)
    lost: bool = False        # cible marquée perdue par l'ONA, ou balise expirée
    ona: dict | None = None   # vieillissement calculé par l'ONA (pod, sigma, status, ageS) : prioritaire

    @classmethod
    def from_msg(cls, m: dict) -> "Report":
        return cls(
            target_id=str(m["target_id"]),
            event_type=str(m["event_type"]),
            timestamp=float(m["timestamp"]),
            lat=float(m["latitude"]),
            lon=float(m["longitude"]),
            confidence=min(1.0, max(0.0, float(m["confidence"]))),
            sigma=max(float(m.get("sigma_x", 0) or 0), float(m.get("sigma_y", 0) or 0)),
            kind=str(m.get("kind", "target")),
            lost=bool(m.get("lost", False)),
            ona=m.get("ona") if isinstance(m.get("ona"), dict) else None,
        )


@dataclass
class Track:
    report: Report
    seen: float = 0.0          # dernière réception (horloge du poste)
    older: tuple | None = None # (horodatage, nombre) : messages plus anciens reçus à la suite

    def flag(self, expire_at: float, text: str) -> None:
        """Une alerte n'apparaît qu'une fois (son délai est prolongé), et 5 au plus par cible."""
        self.flags = [(e, t) for e, t in self.flags if t != text] + [(expire_at, text)]
        del self.flags[:-5]
    outlier: Report | None = None
    flags: list[tuple[float, str]] = field(default_factory=list)  # (expire_at, texte)


class DecisionEngine:
    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.types: dict = cfg["event_types"]
        self.ai: dict = cfg["ai"]
        self.default: dict = cfg.get("default_type", {"label": "Cible", "weight": 15, "live_s": 10, "lost_s": 30,
                                                       "half_life_s": 60, "sigma_growth_m_per_min": 1.0,
                                                       "max_speed_m_s": 2.0})
        self.beacons: dict = cfg.get("beacons", {"live_s": 300, "lost_s": 1800, "half_life_s": 900})
        self.sigma_max: float = cfg.get("sigma_max_m", 50)
        self.hazards = set(self.ai.get("hazard_types", ["fire", "gas", "structural", "hazard"]))
        self.tracks: dict[str, Track] = {}

    # ------------------------------------------------------------------ ingestion + incohérences
    def ingest(self, msg: dict, now: float) -> None:
        if not all(k in msg for k in REQUIRED):
            return
        try:
            r = Report.from_msg(msg)
        except (TypeError, ValueError):
            return
        ttl = self.ai["flag_ttl_s"]
        track = self.tracks.get(r.target_id)
        if track is not None:
            track.seen = now
        if track is None:
            self.tracks[r.target_id] = track = Track(report=r, seen=now)
            if r.timestamp > now + 5:
                track.flag(now + ttl, "Horodatage dans le futur : horloges à vérifier")
            return

        prev = track.report
        if r.timestamp > now + 5:
            track.flag(now + ttl, "Horodatage dans le futur : horloges à vérifier")
        if r.timestamp < prev.timestamp:
            # Un message isolé plus ancien = rejeu possible (écarté). Le même, reçu 3 fois de suite = la source a
            # redémarré (simulation relancée, carte réinitialisée) : on accepte la nouvelle version.
            n = track.older[1] + 1 if track.older and track.older[0] == r.timestamp else 1
            track.older = (r.timestamp, n)
            if n < 3:
                track.flag(now + ttl, "Message plus ancien que le précédent : rejeu possible")
                return
            track.report, track.outlier, track.older = r, None, None
            track.flags = [(now + ttl, "Source redémarrée : nouvelle version de la cible acceptée")]
            return
        track.older = None

        dt = max(r.timestamp - prev.timestamp, 1e-3)
        d = distance_m(prev.lat, prev.lon, r.lat, r.lon)
        vmax = self.types.get(r.event_type, self.default).get("max_speed_m_s", 2.0)
        tolerance = 2 * max(prev.sigma, r.sigma, 1.0)
        if d > tolerance and d / dt > vmax:
            # Saut impossible : on garde l'ancienne position, sauf si le message suivant confirme le saut
            if track.outlier and distance_m(track.outlier.lat, track.outlier.lon, r.lat, r.lon) <= tolerance:
                track.report, track.outlier = r, None
                track.flag(now + ttl, f"Déplacement confirmé de {d:.0f} m : position mise à jour")
            else:
                track.outlier = r
                track.flag(now + ttl, f"Saut de position de {d:.0f} m en {dt:.0f} s (max {vmax:g} m/s) : message écarté")
            return
        track.report, track.outlier = r, None

    # ------------------------------------------------------------------ évaluation
    def _status(self, r: Report, age: float) -> str:
        if r.lost:
            return "LOST"
        t = self.beacons if r.kind == "beacon" else self.types.get(r.event_type, self.default)
        return "LIVE" if age < t["live_s"] else "STALE" if age < t["lost_s"] else "LOST"

    def evaluate(self, now: float) -> dict:
        radius = self.ai["danger_radius_m"]
        # Une cible que l'ONA ne republie plus (carte réinitialisée, ancienne simulation) est oubliée
        forget = self.ai.get("forget_after_s", 300)
        for tid in [k for k, tr in self.tracks.items() if tr.seen and now - tr.seen > forget]:
            del self.tracks[tid]
        rows = []
        for tid, tr in self.tracks.items():
            tr.flags = [(exp, txt) for exp, txt in tr.flags if exp > now]
            r = tr.report
            age = max(0.0, now - r.timestamp)
            t = self.types.get(r.event_type)
            status = self._status(r, age)
            if r.ona:   # même vieillissement que l'ONA et l'Executor (une seule vérité)
                age = float(r.ona.get("ageS", age))
                pod0 = max(r.confidence, 1e-6)
                low = float(r.ona.get("pod", pod0)) < 0.6 * pod0
                status = "STALE" if (r.ona.get("status") == "RESCOUT" or low) else "LIVE"
            rows.append({"tr": tr, "r": r, "age": age, "t": t, "status": status})

        active = [x for x in rows if x["status"] != "LOST"]
        results = []
        for x in rows:
            r, t, age, status, tr = x["r"], x["t"], x["age"], x["status"], x["tr"]
            label = (t or self.default)["label"]
            contribs: list[dict] = []
            limits: list[str] = []

            weight = (t or self.default)["weight"]
            contribs.append({"factor": "type", "label": f"Type : {label.lower()}", "points": weight})

            half_life = self.beacons["half_life_s"] if r.kind == "beacon" else (t or self.default)["half_life_s"]
            conf_eff = r.confidence * 0.5 ** (age / half_life)
            src = "après vieillissement"
            if r.ona and r.ona.get("pod") is not None:
                conf_eff, src = float(r.ona["pod"]), "calculée par l'ONA"
            contribs.append({"factor": "confidence",
                             "label": f"Confiance {conf_eff:.2f} {src} (initiale {r.confidence:.2f})",
                             "points": round(20 * conf_eff, 1)})

            fresh = {"LIVE": (10, "récente"), "STALE": (0, "vieillissante"), "LOST": (-20, "perdue")}[status]
            contribs.append({"factor": "freshness", "label": f"Information {fresh[1]} ({age:.0f} s)",
                             "points": fresh[0]})

            growth = (t or self.default)["sigma_growth_m_per_min"]
            sigma_eff = min(self.sigma_max, r.sigma + growth * age / 60)
            if r.ona and r.ona.get("sigma") is not None:
                sigma_eff = float(r.ona["sigma"])
            contribs.append({"factor": "uncertainty", "label": f"Incertitude de position ±{sigma_eff:.1f} m" if sigma_eff < 10 else f"Incertitude de position ±{sigma_eff:.0f} m",
                             "points": -round(10 * min(1.0, sigma_eff / 25), 1)})

            if status != "LOST":
                if r.event_type == "victim":
                    near = self._nearest(r, [a for a in active if a["r"].event_type in self.hazards])
                    if near and near[1] <= radius:
                        contribs.append({"factor": "proximity",
                                         "label": f"Proche d'un danger : {near[0]} à {near[1]:.0f} m",
                                         "points": 15})
                elif r.event_type in self.hazards:
                    near = self._nearest(r, [a for a in active if a["r"].event_type == "victim"])
                    if near and near[1] <= radius:
                        contribs.append({"factor": "proximity",
                                         "label": f"Menace une victime : {near[0]} à {near[1]:.0f} m",
                                         "points": 10})

            flags = [txt for _, txt in tr.flags]
            if flags:
                contribs.append({"factor": "coherence", "label": "Donnée incohérente à vérifier", "points": -10})
                limits.append("Incohérence signalée : vérifier avant d'agir")
            if status == "LOST":
                limits.append("Donnée trop ancienne : position probablement périmée")
            rescout = bool(r.ona and r.ona.get("status") == "RESCOUT")
            if rescout:
                limits.append("L'ONA demande une re-exploration (RESCOUT) : information trop vieille pour y envoyer "
                              "l'Executor sans votre accord")
            if r.confidence < 0.5:
                limits.append(f"Détection peu sûre (confiance initiale {r.confidence:.2f}) : à confirmer")
            if t is None:
                limits.append("Type d'événement inconnu : poids par défaut (à préciser par l'ONA)")

            total = sum(c["points"] for c in contribs)
            if total < 0:
                limits.append("Score négatif ramené à 0")
            score = round(max(0.0, total), 1)
            level = "off" if status == "LOST" else (
                "critical" if score >= 70 else "serious" if score >= 50 else "caution" if score >= 30 else "normal")
            results.append({
                "rescout": rescout, "threat": any(c["factor"] == "proximity" for c in contribs),
                "target_id": r.target_id, "kind": r.kind, "event_type": r.event_type, "status": status,
                "score": score, "level": level,
                "contributions": sorted(contribs, key=lambda c: -abs(c["points"])),
                "flags": flags, "limits": limits,
            })

        results.sort(key=lambda z: -z["score"])
        for i, z in enumerate(results, 1):
            z["rank"] = i

        # Mission : les cibles pour lesquelles l'Executor emporte quelque chose (kit médical, balle extinctrice).
        # Ordre : d'abord un feu qui menace une victime (il s'étend), puis par score. RESCOUT exclu : l'opérateur
        # peut toujours l'ajouter lui-même (contrôle humain).
        mission_types = set(self.ai.get("mission_types", ["victim", "fire"]))
        candidates = [z for z in results if z["event_type"] in mission_types and z["status"] != "LOST"
                      and not z["rescout"] and z["score"] >= self.ai["mission_min_score"]]
        candidates.sort(key=lambda z: (0 if (z["event_type"] != "victim" and z["threat"]) else 1, -z["score"]))
        candidates = candidates[: self.ai["mission_max_targets"]]
        for z in results:
            z.pop("rescout", None)
            z.pop("threat", None)
        return {
            "model": "regles-v1",
            "generated_at": now,
            "targets": results,
            "mission_proposal": {
                "target_ids": [z["target_id"] for z in candidates],
                "rationale": (f"Victimes et feux actifs (seuil {self.ai['mission_min_score']}, "
                              f"{self.ai['mission_max_targets']} au plus) : d'abord un feu qui menace une victime, "
                              "puis par score. Cibles perdues ou à re-explorer exclues. "
                              "Avis de l'IA pour l'opérateur : les robots décident seuls."),
            },
            "global_factors": [
                {"factor": "type", "label": "Type d'événement", "range": "+20 à +50"},
                {"factor": "confidence", "label": "Confiance après vieillissement", "range": "0 à +20"},
                {"factor": "freshness", "label": "Fraîcheur de l'information", "range": "-20 à +10"},
                {"factor": "uncertainty", "label": "Incertitude de position", "range": "-10 à 0"},
                {"factor": "proximity", "label": "Proximité victime / danger", "range": "0 à +15"},
                {"factor": "coherence", "label": "Incohérence détectée", "range": "-10 à 0"},
            ],
        }

    @staticmethod
    def _nearest(r: Report, others: list[dict]) -> tuple[str, float] | None:
        best = None
        for o in others:
            d = distance_m(r.lat, r.lon, o["r"].lat, o["r"].lon)
            if best is None or d < best[1]:
                best = (o["r"].target_id, d)
        return best
