#!/usr/bin/env python3
"""Service IA du poste de commandement.

Lit les cibles (targets/#) et les balises (beacons/#) publiées par l'ONA sur MQTT, vérifie leur
signature, calcule chaque seconde les priorités,
la proposition de mission et les incohérences, puis publie le tout sur cp/ai/priorities.
Isolé du reste : s'il s'arrête, le dashboard continue de fonctionner sans scores.

Usage : python3 ai/ai_service.py
"""
from __future__ import annotations

import json
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from pycommon.env import connect, load_config, load_env, make_client, require_signatures, resolve  # noqa: E402
from pycommon.signing import SignatureError, Verifier, load_public  # noqa: E402
from pycommon.geo import iso_to_epoch, local_to_latlon  # noqa: E402
from scoring import DecisionEngine  # noqa: E402

OUT_TOPIC = "cp/ai/priorities"


def to_engine(topic: str, d: dict, cfg: dict) -> dict | None:
    """Message du contrat de la phase 1 (targets/<id>, beacons/<id>) -> entrée du moteur de décision."""
    try:
        kind = "beacon" if topic.startswith("beacons/") else "target"
        lat, lon = local_to_latlon(float(d["pos"]["x"]), float(d["pos"]["y"]))
        u = d.get("uncertainty") or {}
        beacon_sigma = cfg.get("beacons", {}).get("default_sigma_m", 1.5)
        return {
            "target_id": str(d["id"]), "kind": kind, "event_type": d.get("eventType") or "unknown",
            "timestamp": iso_to_epoch(d["ts"]), "latitude": lat, "longitude": lon,
            "confidence": d.get("confidence", cfg.get("beacons", {}).get("default_confidence", 0.9) if kind == "beacon" else 0.5),
            "sigma_x": u.get("sigmaX", beacon_sigma if kind == "beacon" else 1.0),
            "sigma_y": u.get("sigmaY", beacon_sigma if kind == "beacon" else 1.0),
            "lost": d.get("status") in ("lost", "expired"),
            "ona": d.get("staleness") if isinstance(d.get("staleness"), dict) else None,
        }
    except (KeyError, TypeError, ValueError):
        return None


def main() -> None:
    env = load_env()
    cfg = load_config()
    engine = DecisionEngine(cfg)
    lock = threading.Lock()
    client = make_client(env, "MQTT_AI", "cp-ai")
    verifier = Verifier({"ona": load_public(resolve(env["ONA_VERIFY_KEY"]))})
    strict = require_signatures(env)
    rejected = 0

    def on_connect(c, _u, _f, rc, _p):
        print(f"[ia] connecté au broker ({rc})")
        c.subscribe([("targets/#", 1), ("beacons/#", 1)])

    def on_message(_c, _u, msg):
        nonlocal rejected
        try:
            data = verifier.verify(msg.payload)
        except SignatureError as e:
            if strict or str(e) != "message non signé":
                rejected += 1
                print(f"[ia] message ignoré ({e}) — {rejected} au total")
                return
            data = json.loads(msg.payload)
        item = to_engine(msg.topic, data, cfg) if isinstance(data, dict) else None
        if item is not None:
            with lock:
                engine.ingest(item, time.time())

    client.on_connect = on_connect
    client.on_message = on_message
    connect(client, env)

    last_top = None
    try:
        while True:
            with lock:
                result = engine.evaluate(time.time())
            client.publish(OUT_TOPIC, json.dumps(result), qos=1, retain=True)
            top = result["targets"][0]["target_id"] if result["targets"] else None
            if top != last_top:
                print(f"[ia] cible prioritaire : {top}  mission proposée : {result['mission_proposal']['target_ids']}")
                last_top = top
            time.sleep(1.0)
    except KeyboardInterrupt:
        pass
    finally:
        client.loop_stop()
        client.disconnect()


if __name__ == "__main__":
    main()
