#!/usr/bin/env python3
"""Vérifie que le journal d'audit (logs/audit.jsonl) n'a pas été modifié.

Chaque ligne contient "prev" = SHA-256 de la ligne précédente (64 zéros pour la première).
Une ligne modifiée, supprimée ou insérée casse la chaîne à cet endroit.

Usage : python3 scripts/verify_audit.py [chemin]
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

path = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parent.parent / "logs" / "audit.jsonl"
if not path.exists():
    sys.exit(f"Journal introuvable : {path}")

prev = "0" * 64
lines = path.read_bytes().split(b"\n")
count = 0
for i, raw in enumerate(lines, 1):
    if not raw:
        continue
    try:
        entry = json.loads(raw)
    except ValueError:
        sys.exit(f"ÉCHEC ligne {i} : JSON illisible")
    if entry.get("prev") != prev:
        sys.exit(f"ÉCHEC ligne {i} : la chaîne est rompue (ligne modifiée, supprimée ou insérée avant celle-ci)")
    prev = hashlib.sha256(raw).hexdigest()
    count += 1
print(f"OK : {count} entrées, chaîne intacte. Empreinte finale : {prev}")
