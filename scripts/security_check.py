#!/usr/bin/env python3
"""Tests de sécurité automatiques : essaie les attaques prévues et vérifie qu'elles échouent.

À lancer sur le poste de commandement, pendant que le broker et le serveur tournent :
  python3 scripts/security_check.py
  python3 scripts/security_check.py --lockout   # teste aussi le blocage après 5 échecs (bloque localhost 5 min)
"""
from __future__ import annotations

import argparse
import base64
import json
import secrets
import ssl
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import paho.mqtt.client as mqtt
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from pycommon.env import load_env, resolve  # noqa: E402
from pycommon.signing import SignatureError, Verifier, load_private, load_public, sign  # noqa: E402

env = load_env()
HOST, PORT = env.get("MQTT_HOST", "localhost"), int(env.get("MQTT_PORT", "8883"))
API = f"https://localhost:{env.get('BACKEND_PORT', '3001')}/api"
CTX = ssl.create_default_context(cafile=resolve(env["MQTT_CA"]))
results: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append((name, ok, detail))
    print(f"  [{'OK ' if ok else 'ÉCHEC'}] {name}{' : ' + detail if detail else ''}")


def mqtt_connect(user: str | None, password: str | None, cert: str | None, key: str | None) -> str:
    """Retourne 'ok' ou la raison du refus."""
    c = mqtt.Client(callback_api_version=mqtt.CallbackAPIVersion.VERSION2, client_id=f"sec-{secrets.token_hex(4)}")
    if user:
        c.username_pw_set(user, password)
    c.tls_set(ca_certs=resolve(env["MQTT_CA"]), certfile=cert, keyfile=key, cert_reqs=ssl.CERT_REQUIRED)
    result = {}
    c.on_connect = lambda _c, _u, _f, rc, _p: result.setdefault("rc", rc)
    try:
        c.connect(HOST, PORT, keepalive=5)
        c.loop_start()
        time.sleep(1.5)
        c.loop_stop()
        c.disconnect()
    except (ssl.SSLError, OSError) as e:
        return f"refusé au niveau TLS ({type(e).__name__})"
    rc = result.get("rc")
    if rc is None:
        return "refusé (connexion fermée par le broker)"
    return "ok" if not rc.is_failure else f"refusé ({rc})"


def client(prefix: str, cid: str) -> mqtt.Client:
    c = mqtt.Client(callback_api_version=mqtt.CallbackAPIVersion.VERSION2, client_id=cid)
    c.username_pw_set(env[f"{prefix}_USER"], env[f"{prefix}_PASSWORD"])
    c.tls_set(ca_certs=resolve(env["MQTT_CA"]), certfile=resolve(env[f"{prefix}_CERT"]),
              keyfile=resolve(env[f"{prefix}_KEY"]), cert_reqs=ssl.CERT_REQUIRED)
    c.connect(HOST, PORT, keepalive=10)
    c.loop_start()
    return c


def api(path: str, method: str = "GET", body: dict | None = None, token: str | None = None) -> tuple[int, dict]:
    req = urllib.request.Request(API + path, method=method, data=json.dumps(body).encode() if body else None,
                                 headers={"content-type": "application/json",
                                          **({"authorization": f"Bearer {token}"} if token else {})})
    try:
        with urllib.request.urlopen(req, context=CTX, timeout=10) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--lockout", action="store_true")
    args = ap.parse_args()
    ona = ("MQTT_ONA_USER", "MQTT_ONA_PASSWORD", "MQTT_ONA_CERT", "MQTT_ONA_KEY")

    print("1. Broker MQTT : TLS mutuel + mot de passe")
    r = mqtt_connect(env[ona[0]], env[ona[1]], resolve(env[ona[2]]), resolve(env[ona[3]]))
    check("Composant légitime (certificat + mot de passe)", r == "ok", r)
    r = mqtt_connect(env[ona[0]], env[ona[1]], None, None)
    check("Bon mot de passe mais sans certificat client", r != "ok", r)
    r = mqtt_connect(env[ona[0]], "mauvais-mot-de-passe", resolve(env[ona[2]]), resolve(env[ona[3]]))
    check("Certificat valide mais mauvais mot de passe", r != "ok", r)
    r = mqtt_connect(None, None, resolve(env[ona[2]]), resolve(env[ona[3]]))
    check("Connexion anonyme", r != "ok", r)

    print("2. Droits par topic (ACL)")
    seen: list[str] = []
    spy = client("MQTT_BACKEND", f"sec-spy-{secrets.token_hex(3)}")
    spy.on_message = lambda _c, _u, m: seen.append(m.topic)
    spy.subscribe("ona/#", qos=1)
    time.sleep(1)
    ai = client("MQTT_AI", f"sec-ai-{secrets.token_hex(3)}")
    ai.publish("ona/acl_test", "{}", qos=1)
    time.sleep(1.5)
    check("Le service IA ne peut pas publier sur les topics de l'ONA (ona/#)", "ona/acl_test" not in seen,
          "message bloqué par le broker" if "ona/acl_test" not in seen else "message passé !")
    ai.loop_stop(); ai.disconnect()

    print("3. Signatures Ed25519 côté serveur")
    creds = (Path(resolve("secrets/dashboard-credentials.txt"))).read_text(encoding="utf-8", errors="replace")
    obs_pw = next(line.split(":", 1)[1].strip() for line in creds.splitlines() if line.startswith("observateur"))
    status, body = api("/auth/login", "POST", {"username": "observateur", "password": obs_pw})
    token = body.get("token")
    check("Connexion observateur", status == 200 and bool(token), f"HTTP {status}")
    status, _ = api("/integrity")
    check("API sans jeton refusée", status == 401, f"HTTP {status}")

    ona_c = client("MQTT_ONA", f"sec-ona-{secrets.token_hex(3)}")
    ona_key = load_private(resolve(env["ONA_SIGNING_KEY"]))
    from pycommon.geo import iso_utc
    # Cible de test : marquée perdue et de type obstacle, elle n'entre jamais dans une mission
    target = {"id": "TEST-SECU", "pos": {"x": -2.0, "y": -2.0}, "ts": iso_utc(time.time()), "confidence": 0.99,
              "status": "lost", "eventType": "obstacle"}

    def rejected_after(payload: str, expected: str) -> tuple[bool, str]:
        before = api("/integrity", token=token)[1]
        ona_c.publish("targets/TEST-SECU", payload, qos=1)
        time.sleep(1.5)
        after = api("/integrity", token=token)[1]
        last = (after.get("last_rejection") or {}).get("reason", "")
        return after["rejected"] > before["rejected"] and expected in last, last or "aucun rejet"

    ok, why = rejected_after(json.dumps(target), "non signé")
    check("Message non signé rejeté", ok, why)
    fake = Ed25519PrivateKey.generate()
    ok, why = rejected_after(sign(fake, "ona", target), "signature invalide")
    check("Message signé avec une fausse clé rejeté", ok, why)
    legit = sign(ona_key, "ona", target)
    ona_c.publish("targets/TEST-SECU", legit, qos=1)
    time.sleep(1)
    ok, why = rejected_after(legit, "rejoué")
    check("Message légitime rejoué rejeté", ok, why)
    env_old = json.loads(sign(ona_key, "ona", target))
    old_ts = f"{time.time() - 1200:.3f}"
    msg = f"v1|ona|{old_ts}|{env_old['nonce']}|{env_old['data']}".encode()
    env_old.update(ts=old_ts, sig=base64.b64encode(ona_key.sign(msg)).decode())
    ok, why = rejected_after(json.dumps(env_old), "trop ancien")
    check("Message signé vieux de 20 minutes rejeté", ok, why)
    tampered = json.loads(sign(ona_key, "ona", target))
    tampered["data"] = tampered["data"].replace("obstacle", "victim")
    ok, why = rejected_after(json.dumps(tampered), "signature invalide")
    check("Message modifié en route rejeté", ok, why)
    ona_c.loop_stop(); ona_c.disconnect(); spy.loop_stop(); spy.disconnect()

    print("4. Commandes vers l'Executor (cmd/#)")
    verifier = Verifier({"cp": load_public(resolve(env["CP_VERIFY_KEY"]))})
    fake_cmd = {"kind": "cmd", "id": "P-FAKE", "ts": "2026-12-01T00:00:00Z", "source": "dashboard",
                "payload": {"action": "assign-plan", "items": [{"id": "T-01", "pos": {"x": 0, "y": 0}}]}}
    for label, payload in [("Commande non signée", json.dumps(fake_cmd)),
                           ("Commande signée par une fausse clé", sign(fake, "cp", fake_cmd))]:
        try:
            verifier.verify(payload)
            check(f"{label} rejetée par l'ONA", False, "acceptée !")
        except SignatureError as e:
            check(f"{label} rejetée par l'ONA", True, str(e))

    print("5. Dashboard")
    status, _ = api("/auth/logout", "POST", token=token)
    status2, _ = api("/integrity", token=token)
    check("Jeton révoqué après déconnexion", status == 204 and status2 == 401, f"HTTP {status2} après déconnexion")
    if args.lockout:
        codes = [api("/auth/login", "POST", {"username": "operateur", "password": "faux"})[0] for _ in range(6)]
        check("Blocage après 5 échecs de connexion", codes[-1] == 429, f"codes {codes}")

    failed = [r for r in results if not r[1]]
    print(f"\n{len(results) - len(failed)}/{len(results)} vérifications réussies.")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
