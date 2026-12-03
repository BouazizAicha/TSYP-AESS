"""Outils communs aux scripts Python : lecture du .env, de la config partagée, client MQTT sécurisé."""
from __future__ import annotations

import json
import math
import ssl
from pathlib import Path

import paho.mqtt.client as mqtt

ROOT = Path(__file__).resolve().parent.parent


def read_text(path: Path) -> str:
    """Lit un fichier texte UTF-8, ou Windows (cp1252) s'il a été écrit par Python sous Windows."""
    raw = Path(path).read_bytes()
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw.decode("cp1252", errors="replace")


def load_env(path: Path | None = None) -> dict[str, str]:
    path = path or ROOT / ".env"
    if not path.exists():
        raise SystemExit("Fichier .env introuvable : lancez d'abord  python3 scripts/setup.py")
    env: dict[str, str] = {}
    for line in read_text(path).splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        env[key.strip()] = value.strip()
    # Les variables d'environnement priment pour l'adresse du broker (docker-compose : MQTT_HOST=mosquitto)
    import os
    for key in ("MQTT_HOST", "MQTT_PORT"):
        if os.environ.get(key):
            env[key] = os.environ[key]
    return env


def load_config() -> dict:
    return json.loads((ROOT / "config" / "event-types.json").read_text(encoding="utf-8"))


def resolve(path: str) -> str:
    p = Path(path)
    return str(p if p.is_absolute() else ROOT / p)


def make_client(env: dict[str, str], prefix: str, client_id: str, persistent: bool = True) -> mqtt.Client:
    """Client MQTT avec TLS + identifiant/mot de passe.

    persistent=True : session conservée par le broker (clean_session=False) pour que
    les messages QoS 1 reçus pendant une coupure soient livrés au retour.
    """
    client = mqtt.Client(
        callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
        client_id=client_id,
        clean_session=not persistent,
    )
    client.username_pw_set(env[f"{prefix}_USER"], env[f"{prefix}_PASSWORD"])
    # TLS mutuel : le broker vérifie notre certificat client, nous vérifions le sien
    cert = env.get(f"{prefix}_CERT")
    key = env.get(f"{prefix}_KEY")
    client.tls_set(ca_certs=resolve(env["MQTT_CA"]),
                   certfile=resolve(cert) if cert else None,
                   keyfile=resolve(key) if key else None,
                   cert_reqs=ssl.CERT_REQUIRED, tls_version=ssl.PROTOCOL_TLS_CLIENT)
    client.reconnect_delay_set(min_delay=1, max_delay=5)
    return client


def connect(client: mqtt.Client, env: dict[str, str]) -> None:
    client.connect_async(env.get("MQTT_HOST", "localhost"), int(env.get("MQTT_PORT", "8883")), keepalive=10)
    client.loop_start()


def distance_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Distance approchée (équirectangulaire), largement suffisante à l'échelle d'un bâtiment."""
    k = 111_320.0
    dx = (lon2 - lon1) * k * math.cos(math.radians((lat1 + lat2) / 2))
    dy = (lat2 - lat1) * k
    return math.hypot(dx, dy)


def require_signatures(env: dict[str, str]) -> bool:
    return env.get("REQUIRE_SIGNATURES", "true").lower() != "false"
