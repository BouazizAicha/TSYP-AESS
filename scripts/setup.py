#!/usr/bin/env python3
"""Prépare tous les secrets du poste de commandement, en une commande.

Génère :
  - une autorité de certification locale, un certificat serveur (MQTT, HTTPS/WSS, Foxglove)
    et un certificat client par composant (TLS mutuel avec le broker) ;
  - les comptes MQTT (mots de passe aléatoires) au format Mosquitto 2 et les droits par topic ;
  - deux paires de clés Ed25519 pour signer les messages :
      ONA -> poste de commandement (cibles, robots, battement de cœur)
      poste de commandement -> ONA (missions de l'Executor) ;
  - la configuration Mosquitto, le fichier .env et les identifiants du dashboard.

Rien de tout cela n'est commité (voir .gitignore).

Usage :
  python3 scripts/setup.py --host 192.168.224.128    # ajoute l'IP de la VM au certificat
  python3 scripts/setup.py --force                   # régénère tout
  python3 scripts/setup.py --export-ona ona-bundle   # paquet minimal pour la machine de l'ONA
"""
from __future__ import annotations

import argparse
import base64
import datetime as dt
import hashlib
import ipaddress
import os
import secrets
import shutil
import socket
import sys
from pathlib import Path

try:
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec, ed25519
    from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
except ImportError:  # pragma: no cover
    sys.exit("Il manque le paquet 'cryptography' : pip install -r requirements.txt")

ROOT = Path(__file__).resolve().parent.parent
CERTS = ROOT / "broker" / "certs"
CLIENTS = CERTS / "clients"
SECRETS = ROOT / "secrets"
KEYS = SECRETS / "keys"
BROKER = ROOT / "broker"

MQTT_USERS = {
    "ona_bridge": "MQTT_ONA",      # côté ONA : publie ona/#, lit les missions
    "cp_backend": "MQTT_BACKEND",  # serveur NestJS du poste de commandement
    "cp_ai": "MQTT_AI",            # service IA Python
}

ACL = """# Droits par topic (généré par scripts/setup.py) - contrat de la phase 1 (docs/ona-contract.md)
# Principe du moindre privilège : chaque composant n'a que les droits dont il a besoin.

# ONA (bridge ROS 2 <-> MQTT) : publie l'état du terrain, reçoit les commandes
user ona_bridge
topic write targets/#
topic write robots/#
topic write events/#
topic write beacons/#
topic write missions/#
topic write ona/#
topic read cmd/#

# Serveur du poste de commandement : lit tout, n'envoie que des commandes
user cp_backend
topic read targets/#
topic read robots/#
topic read events/#
topic read beacons/#
topic read missions/#
topic read ona/#
topic read cp/ai/#
topic write cmd/#

# Service IA : lit cibles et balises, publie ses priorités
user cp_ai
topic read targets/#
topic read beacons/#
topic write cp/ai/#
"""



def _not_after(cert):
    """Fin de validité en UTC, quelle que soit la version de cryptography (Ubuntu 22.04 fournit la 3.4)."""
    v = getattr(cert, "not_valid_after_utc", None)
    return v if v is not None else cert.not_valid_after.replace(tzinfo=dt.timezone.utc)

def mosquitto_hash(password: str, iterations: int = 101) -> str:
    """Hash au format Mosquitto 2 ($7$ = PBKDF2-SHA512), identique à mosquitto_passwd."""
    salt = os.urandom(12)
    digest = hashlib.pbkdf2_hmac("sha512", password.encode(), salt, iterations, dklen=64)
    return f"$7${iterations}${base64.b64encode(salt).decode()}${base64.b64encode(digest).decode()}"


def scrypt_hash(password: str) -> str:
    """Hash des mots de passe du dashboard, vérifié côté NestJS avec crypto.scrypt."""
    salt = os.urandom(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=16384, r=8, p=1, dklen=64)
    return f"scrypt:{base64.b64encode(salt).decode()}:{base64.b64encode(digest).decode()}"  # pas de $ : docker compose lit aussi .env


def readable_password() -> str:
    words = ["balise", "rover", "ecran", "radar", "signal", "relais", "orbite", "tunnel",
             "carte", "phare", "boussole", "sonde", "vecteur", "station", "antenne", "trace"]
    return "-".join(secrets.choice(words) for _ in range(3)) + "-" + str(secrets.randbelow(90) + 10)


def local_names() -> tuple[set[str], set[str]]:
    dns = {"localhost", "mosquitto", "cp"}  # noms des services docker-compose
    ips = {"127.0.0.1", "::1"}
    try:
        host = socket.gethostname()
        dns.add(host)
        for info in socket.getaddrinfo(host, None):
            ips.add(info[4][0].split("%")[0])
    except OSError:
        pass
    return dns, ips


def wtext(path: Path, text: str) -> None:
    """Écrit en UTF-8 avec des fins de ligne LF, aussi sous Windows (lus ensuite par Docker et Linux)."""
    path.write_bytes(text.encode("utf-8"))


def private(path: Path) -> None:
    try:
        path.chmod(0o600)
    except OSError:
        pass


def write_key(path: Path, k) -> None:
    path.write_bytes(k.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                     serialization.NoEncryption()))
    private(path)


def make_certs(extra_hosts: list[str]) -> None:
    CERTS.mkdir(parents=True, exist_ok=True)
    CLIENTS.mkdir(parents=True, exist_ok=True)
    now = dt.datetime.now(dt.timezone.utc)
    validity = dt.timedelta(days=365)

    ca_key = ec.generate_private_key(ec.SECP256R1())
    ca_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Living Map CP - CA locale")])
    ca_cert = (
        x509.CertificateBuilder()
        .subject_name(ca_name).issuer_name(ca_name)
        .public_key(ca_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(minutes=5)).not_valid_after(now + validity)
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key()), critical=False)
        .add_extension(x509.KeyUsage(digital_signature=True, key_cert_sign=True, crl_sign=True,
                                     content_commitment=False, key_encipherment=False,
                                     data_encipherment=False, key_agreement=False,
                                     encipher_only=False, decipher_only=False), critical=True)
        .sign(ca_key, hashes.SHA256())
    )

    def leaf(cn: str, usage, san=None):
        key = ec.generate_private_key(ec.SECP256R1())
        b = (
            x509.CertificateBuilder()
            .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)]))
            .issuer_name(ca_name)
            .public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - dt.timedelta(minutes=5)).not_valid_after(now + validity)
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(x509.ExtendedKeyUsage([usage]), critical=False)
            .add_extension(x509.KeyUsage(digital_signature=True, key_encipherment=False, key_cert_sign=False,
                                         crl_sign=False, content_commitment=False, data_encipherment=False,
                                         key_agreement=True, encipher_only=False, decipher_only=False), critical=True)
            .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
            .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), critical=False)
        )
        if san:
            b = b.add_extension(x509.SubjectAlternativeName(san), critical=False)
        return key, b.sign(ca_key, hashes.SHA256())

    dns, ips = local_names()
    for h in extra_hosts:
        try:
            ipaddress.ip_address(h)
            ips.add(h)
        except ValueError:
            dns.add(h)
    san = [x509.DNSName(d) for d in sorted(dns)] + [x509.IPAddress(ipaddress.ip_address(i)) for i in sorted(ips)]

    pem = serialization.Encoding.PEM
    (CERTS / "ca.crt").write_bytes(ca_cert.public_bytes(pem))
    write_key(SECRETS / "ca.key", ca_key)
    key, cert = leaf("living-map-command-post", ExtendedKeyUsageOID.SERVER_AUTH, san)
    (CERTS / "server.crt").write_bytes(cert.public_bytes(pem))
    write_key(CERTS / "server.key", key)
    for user in MQTT_USERS:
        key, cert = leaf(user, ExtendedKeyUsageOID.CLIENT_AUTH)
        (CLIENTS / f"{user}.crt").write_bytes(cert.public_bytes(pem))
        write_key(CLIENTS / f"{user}.key", key)
    print(f"  certificat serveur valable pour : {', '.join(sorted(dns) + sorted(ips))}")
    print(f"  certificats clients : {', '.join(MQTT_USERS)}")


def renew_server_cert(hosts: list[str]) -> None:
    """Ajoute des noms ou adresses au certificat du broker (même autorité : rien à réinstaller ailleurs).

    Utile quand l'ONA tourne sur une autre machine (VM Ubuntu) et se connecte avec l'adresse IP du PC.
    Ne fait rien si tout est déjà couvert.
    """
    ca_key = serialization.load_pem_private_key((SECRETS / "ca.key").read_bytes(), password=None)
    ca_cert = x509.load_pem_x509_certificate((CERTS / "ca.crt").read_bytes())
    old = x509.load_pem_x509_certificate((CERTS / "server.crt").read_bytes())
    try:
        old_san = old.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
        dns = set(old_san.get_values_for_type(x509.DNSName))
        ips = {str(i) for i in old_san.get_values_for_type(x509.IPAddress)}
    except x509.ExtensionNotFound:
        dns, ips = local_names()
    wanted_dns, wanted_ips = set(), set()
    for h in hosts:
        try:
            wanted_ips.add(str(ipaddress.ip_address(h)))
        except ValueError:
            wanted_dns.add(h)
    if wanted_dns <= dns and wanted_ips <= ips:
        print(f"  certificat du broker déjà valable pour : {', '.join(sorted(wanted_dns | wanted_ips))}")
        return
    dns |= wanted_dns
    ips |= wanted_ips
    now = dt.datetime.now(dt.timezone.utc)
    key = ec.generate_private_key(ec.SECP256R1())
    san = [x509.DNSName(d) for d in sorted(dns)] + [x509.IPAddress(ipaddress.ip_address(i)) for i in sorted(ips)]
    cert = (
        x509.CertificateBuilder()
        .subject_name(old.subject).issuer_name(ca_cert.subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(minutes=5))
        .not_valid_after(min(now + dt.timedelta(days=365), _not_after(ca_cert)))
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
        .add_extension(x509.KeyUsage(digital_signature=True, key_encipherment=False, key_cert_sign=False,
                                     crl_sign=False, content_commitment=False, data_encipherment=False,
                                     key_agreement=True, encipher_only=False, decipher_only=False), critical=True)
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
        .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), critical=False)
        .add_extension(x509.SubjectAlternativeName(san), critical=False)
        .sign(ca_key, hashes.SHA256())
    )
    write_key(CERTS / "server.key", key)
    (CERTS / "server.crt").write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    print(f"  certificat du broker renouvelé, valable pour : {', '.join(sorted(dns) + sorted(ips))}")


def make_signing_keys() -> None:
    KEYS.mkdir(parents=True, exist_ok=True)
    for name in ("ona", "cp"):
        k = ed25519.Ed25519PrivateKey.generate()
        write_key(KEYS / f"{name}_signing.pem", k)
        (KEYS / f"{name}_verify.pem").write_bytes(k.public_key().public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo))
    print("  clés Ed25519 : ona (signe les données), cp (signe les missions)")


def export_ona(dest: Path) -> None:
    """Paquet minimal pour la machine de l'ONA : uniquement ce dont le bridge et Foxglove ont besoin."""
    env_path = ROOT / ".env"
    if not env_path.exists():
        sys.exit("Lancez d'abord  python3 scripts/setup.py")
    env = dict(line.split("=", 1) for line in env_path.read_bytes().decode("utf-8", errors="replace").splitlines() if "=" in line and not line.startswith("#"))
    keep = ["MQTT_HOST", "MQTT_PORT", "MQTT_CA", "MQTT_ONA_USER", "MQTT_ONA_PASSWORD", "MQTT_ONA_CERT", "MQTT_ONA_KEY",
            "ONA_SIGNING_KEY", "CP_VERIFY_KEY", "REQUIRE_SIGNATURES", "TLS_CERT", "TLS_KEY"]
    dest.mkdir(parents=True, exist_ok=True)
    files = ["broker/certs/ca.crt", "broker/certs/clients/ona_bridge.crt", "broker/certs/clients/ona_bridge.key",
             "secrets/keys/ona_signing.pem", "secrets/keys/cp_verify.pem",
             "broker/certs/server.crt", "broker/certs/server.key"]
    for f in files:
        (dest / f).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / f, dest / f)
    lines = ["# Paquet ONA généré par scripts/setup.py --export-ona : à copier à la racine du dépôt sur la VM ROS 2",
             "# MQTT_HOST doit pointer vers la machine du broker (IP du poste de commandement)"]
    lines += [f"{k}={env[k]}" for k in keep if k in env]
    wtext(dest / ".env", "\n".join(lines) + "\n")
    private(dest / ".env")
    print(f"Paquet ONA écrit dans {dest} : copiez son contenu à la racine du dépôt sur la machine de l'ONA,")
    print("puis remplacez MQTT_HOST par l'adresse du poste de commandement dans son .env.")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--host", action="append", default=[], help="nom ou IP à ajouter au certificat (répétable)")
    ap.add_argument("--mqtt-port", type=int, default=8883)
    ap.add_argument("--backend-port", type=int, default=3001)
    ap.add_argument("--operator-password", help="mot de passe de l'opérateur (sinon aléatoire)")
    ap.add_argument("--observer-password", help="mot de passe de l'observateur (sinon aléatoire)")
    ap.add_argument("--export-ona", metavar="DOSSIER", help="exporte le paquet minimal pour la machine de l'ONA")
    ap.add_argument("--force", action="store_true", help="écrase une installation existante")
    ap.add_argument("--add-hosts", action="store_true",
                    help="ajoute seulement les --host au certificat du broker (installation existante)")
    args = ap.parse_args()

    if args.add_hosts:
        renew_server_cert(args.host)
        return

    if args.export_ona:
        export_ona(Path(args.export_ona).resolve())
        return

    env_path = ROOT / ".env"
    if env_path.exists() and not args.force:
        sys.exit(".env existe déjà. Relancez avec --force pour tout régénérer.")

    SECRETS.mkdir(exist_ok=True)
    (BROKER / "data").mkdir(parents=True, exist_ok=True)

    print("1/5 Certificats TLS (serveur + clients)")
    make_certs(args.host)

    print("2/5 Clés de signature des messages")
    make_signing_keys()

    print("3/5 Comptes MQTT et droits par topic")
    mqtt_pw = {u: secrets.token_urlsafe(24) for u in MQTT_USERS}
    wtext(BROKER / "passwd", "".join(f"{u}:{mosquitto_hash(p)}\n" for u, p in mqtt_pw.items()))
    wtext(BROKER / "acl", ACL)
    private(BROKER / "passwd")
    private(BROKER / "acl")

    print("4/5 Configuration Mosquitto")
    p = lambda path: Path(path).resolve().as_posix()  # noqa: E731
    wtext(BROKER / "mosquitto.conf", f"""# Généré par scripts/setup.py pour cette machine
per_listener_settings false
allow_anonymous false
password_file {p(BROKER / 'passwd')}
acl_file {p(BROKER / 'acl')}

# Les messages QoS 1 sont gardés pendant une coupure, même si le broker redémarre
persistence true
persistence_location {p(BROKER / 'data')}/
max_queued_messages 5000
# Messages de plus de 256 Ko refusés
max_packet_size 262144

log_dest stdout
log_type error
log_type warning
log_type notice

# Un seul point d'entrée : TLS mutuel (certificat client obligatoire) + mot de passe
listener {args.mqtt_port}
max_connections 32
cafile {p(CERTS / 'ca.crt')}
certfile {p(CERTS / 'server.crt')}
keyfile {p(CERTS / 'server.key')}
require_certificate true
use_identity_as_username false
tls_version tlsv1.2
""")

    # Variante pour docker-compose : mêmes fichiers, montés dans /mosquitto/config
    wtext(BROKER / "mosquitto.docker.conf", f"""# Généré par scripts/setup.py pour docker-compose
per_listener_settings false
allow_anonymous false
password_file /mosquitto/config/passwd
acl_file /mosquitto/config/acl
persistence true
persistence_location /mosquitto/data/
max_queued_messages 5000
max_packet_size 262144
log_dest stdout
listener {args.mqtt_port}
max_connections 32
cafile /mosquitto/config/certs/ca.crt
certfile /mosquitto/config/certs/server.crt
keyfile /mosquitto/config/certs/server.key
require_certificate true
use_identity_as_username false
tls_version tlsv1.2
""")

    print("5/5 Fichier .env et comptes du dashboard")
    op_pw = args.operator_password or readable_password()
    obs_pw = args.observer_password or readable_password()
    lines = [
        "# Généré par scripts/setup.py - NE JAMAIS COMMITER CE FICHIER",
        "MQTT_HOST=localhost",
        f"MQTT_PORT={args.mqtt_port}",
        "MQTT_CA=broker/certs/ca.crt",
    ]
    for user, prefix in MQTT_USERS.items():
        lines += [f"{prefix}_USER={user}", f"{prefix}_PASSWORD={mqtt_pw[user]}",
                  f"{prefix}_CERT=broker/certs/clients/{user}.crt", f"{prefix}_KEY=broker/certs/clients/{user}.key"]
    lines += [
        "# Signatures Ed25519 : l'ONA signe ses données, le poste de commandement signe ses missions",
        "ONA_SIGNING_KEY=secrets/keys/ona_signing.pem",
        "ONA_VERIFY_KEY=secrets/keys/ona_verify.pem",
        "CP_SIGNING_KEY=secrets/keys/cp_signing.pem",
        "CP_VERIFY_KEY=secrets/keys/cp_verify.pem",
        "REQUIRE_SIGNATURES=true",
        f"JWT_SECRET={secrets.token_urlsafe(48)}",
        "JWT_TTL_S=28800",
        "DASHBOARD_OPERATOR_USER=operateur",
        f"DASHBOARD_OPERATOR_HASH={scrypt_hash(op_pw)}",
        "DASHBOARD_OBSERVER_USER=observateur",
        f"DASHBOARD_OBSERVER_HASH={scrypt_hash(obs_pw)}",
        f"BACKEND_PORT={args.backend_port}",
        "TLS_CERT=broker/certs/server.crt",
        "TLS_KEY=broker/certs/server.key",
        "CORS_ORIGINS=http://localhost:3000",
    ]
    wtext(env_path, "\n".join(lines) + "\n")
    private(env_path)

    creds = SECRETS / "dashboard-credentials.txt"
    wtext(creds, f"operateur   : {op_pw}\nobservateur : {obs_pw}\n")
    private(creds)
    print("\nInstallation terminée.")
    print(f"  Identifiants du dashboard (aussi dans {creds.relative_to(ROOT)}) :")
    print(f"    operateur   / {op_pw}")
    print(f"    observateur / {obs_pw}")
    print(f"  Lancer le broker : mosquitto -c {p(BROKER / 'mosquitto.conf')}")


if __name__ == "__main__":
    main()
