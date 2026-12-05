"""Appairage de la VM ROS 2 : envoie les clés du poste de commandement une seule fois, sur le réseau local.

Lancé par PREPARER-VM.bat (dans un conteneur Python, rien à installer sous Windows).
Les clés ne passent jamais par GitHub. Elles ne sont servies qu'à qui connaît le code affiché,
une seule fois, pendant 15 minutes au plus, puis le serveur s'arrête.
"""
from __future__ import annotations

import io
import secrets
import sys
import threading
import time
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(sys.argv[1] if len(sys.argv) > 1 else "/data")
PORT = 8099
TIMEOUT_S = 15 * 60
MAX_FAILURES = 30
ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"  # sans 0/o, 1/l/i : facile à recopier
ITEMS = [".env", "secrets", "broker/certs"]


def build_zip() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for item in ITEMS:
            p = ROOT / item
            if not p.exists():
                raise SystemExit(f"Il manque {item} : lancez d'abord DEMARRER-AVEC-VM.bat.")
            files = [p] if p.is_file() else sorted(f for f in p.rglob("*") if f.is_file())
            for f in files:
                z.write(f, f.relative_to(ROOT).as_posix())
    return buf.getvalue()


def main() -> None:
    payload = build_zip()
    code = "".join(secrets.choice(ALPHABET) for _ in range(4)) + "-" + "".join(secrets.choice(ALPHABET) for _ in range(4))
    state = {"failures": 0, "done": False}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            if self.path.strip("/") == code and not state["done"]:
                self.send_response(200)
                self.send_header("Content-Type", "application/zip")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)
                state["done"] = True
                print(f"\n  OK : cles envoyees a la VM ({self.client_address[0]}). Vous pouvez fermer cette fenetre.\n", flush=True)
                threading.Thread(target=server.shutdown, daemon=True).start()
                return
            state["failures"] += 1
            print(f"  Code refuse depuis {self.client_address[0]} ({state['failures']}/{MAX_FAILURES})", flush=True)
            self.send_response(403)
            self.end_headers()
            if state["failures"] >= MAX_FAILURES:
                print("  Trop d'essais : arret par securite. Relancez PREPARER-VM.bat.", flush=True)
                threading.Thread(target=server.shutdown, daemon=True).start()

        def log_message(self, *args):  # pas de journal HTTP brut
            pass

    server = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    threading.Timer(TIMEOUT_S, lambda: (print("  Delai depasse (15 min) : arret.", flush=True), server.shutdown())).start()
    print("", flush=True)
    print("  ==============================================", flush=True)
    print(f"     CODE A TAPER SUR LA VM :   {code}", flush=True)
    print("  ==============================================", flush=True)
    print("  Sur la VM :  cd ~/TSYP-AESS  puis  bash DEMARRER-VM.sh", flush=True)
    print("  (valable une seule fois, 15 minutes au plus)", flush=True)
    server.serve_forever()
    time.sleep(0.5)
    sys.exit(0)


if __name__ == "__main__":
    main()
