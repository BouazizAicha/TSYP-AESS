"""Signature des messages entre l'ONA et le poste de commandement (Ed25519).

Le TLS protège le transport ; la signature protège le CONTENU de bout en bout :
  - l'ONA signe ses données avec sa clé privée, le poste de commandement les vérifie avec la clé publique ;
  - le poste de commandement signe les missions, l'ONA (et l'Executor) les vérifie.
Chaque côté ne détient que la clé publique de l'autre : il ne peut pas fabriquer ses messages.

Enveloppe JSON (identique côté Node.js, voir backend/src/signing.ts) :
  {"v": 1, "kid": "ona", "ts": "1795816352.689", "nonce": "<hex 16>", "data": "<JSON>", "sig": "<base64>"}
La signature porte sur la chaîne  v1|kid|ts|nonce|data  ; "data" est transmis tel quel (pas de
re-sérialisation), donc la vérification est identique dans tous les langages.
Anti-rejeu : horodatage dans une fenêtre de 10 minutes et nonce jamais vu deux fois.
"""
from __future__ import annotations

import base64
import json
import secrets
import time
from collections import OrderedDict

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from cryptography.hazmat.primitives.serialization import load_pem_private_key, load_pem_public_key

MAX_AGE_S = 600
MAX_FUTURE_S = 60


class SignatureError(Exception):
    pass


def load_private(path: str) -> Ed25519PrivateKey:
    with open(path, "rb") as f:
        key = load_pem_private_key(f.read(), password=None)
    if not isinstance(key, Ed25519PrivateKey):
        raise SignatureError("clé privée Ed25519 attendue")
    return key


def load_public(path: str) -> Ed25519PublicKey:
    with open(path, "rb") as f:
        key = load_pem_public_key(f.read())
    if not isinstance(key, Ed25519PublicKey):
        raise SignatureError("clé publique Ed25519 attendue")
    return key


def _message(kid: str, ts: str, nonce: str, data: str) -> bytes:
    return f"v1|{kid}|{ts}|{nonce}|{data}".encode("utf-8")


def sign(key: Ed25519PrivateKey, kid: str, payload: object) -> str:
    data = json.dumps(payload, separators=(",", ":"), ensure_ascii=False)
    ts = f"{time.time():.3f}"
    nonce = secrets.token_hex(16)
    sig = base64.b64encode(key.sign(_message(kid, ts, nonce, data))).decode()
    return json.dumps({"v": 1, "kid": kid, "ts": ts, "nonce": nonce, "data": data, "sig": sig},
                      separators=(",", ":"), ensure_ascii=False)


class Verifier:
    """Vérifie signature, fraîcheur et unicité ; garde les nonces vus pendant MAX_AGE_S."""

    def __init__(self, keys: dict[str, Ed25519PublicKey]):
        self.keys = keys
        self.seen: "OrderedDict[str, float]" = OrderedDict()

    def verify(self, raw: bytes | str, now: float | None = None) -> object:
        now = time.time() if now is None else now
        try:
            env = json.loads(raw)
        except ValueError as e:
            raise SignatureError("message illisible") from e
        if not isinstance(env, dict) or env.get("v") != 1 or not all(
                isinstance(env.get(k), str) for k in ("kid", "ts", "nonce", "data", "sig")):
            raise SignatureError("message non signé")
        key = self.keys.get(env["kid"])
        if key is None:
            raise SignatureError(f"émetteur inconnu « {env['kid'][:16]} »")
        try:
            key.verify(base64.b64decode(env["sig"], validate=True),
                       _message(env["kid"], env["ts"], env["nonce"], env["data"]))
        except (InvalidSignature, ValueError) as e:
            raise SignatureError("signature invalide") from e
        ts = float(env["ts"])
        if ts < now - MAX_AGE_S:
            raise SignatureError("message trop ancien")
        if ts > now + MAX_FUTURE_S:
            raise SignatureError("horodatage dans le futur")
        while self.seen and next(iter(self.seen.values())) < now:
            self.seen.popitem(last=False)
        if env["nonce"] in self.seen:
            raise SignatureError("message rejoué")
        self.seen[env["nonce"]] = ts + MAX_AGE_S + MAX_FUTURE_S
        return json.loads(env["data"])
