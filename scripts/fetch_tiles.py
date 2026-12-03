#!/usr/bin/env python3
"""Télécharge les tuiles de la zone d'intervention pour une carte qui marche SANS internet.

À lancer une fois, avec internet, avant la démo. Les tuiles vont dans maps/tiles/ et le
dashboard les utilise automatiquement.

Respect de la politique d'usage des tuiles OpenStreetMap (operations.osmfoundation.org/policies/tiles) :
au plus 250 tuiles, une requête à la fois, User-Agent identifiable, tuiles déjà présentes non retéléchargées.
Pour une zone plus grande, utilisez un fournisseur qui l'autorise (--url).

Usage :
  python3 scripts/fetch_tiles.py                     # zone de 250 m autour du point d'ancrage, zooms 16 à 19
  python3 scripts/fetch_tiles.py --radius 150 --dry-run
"""
from __future__ import annotations

import argparse
import json
import math
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "maps" / "tiles"
MAX_TILES = 250


def tile_xy(lat: float, lon: float, z: int) -> tuple[int, int]:
    n = 2 ** z
    x = int((lon + 180.0) / 360.0 * n)
    lat_r = math.radians(lat)
    y = int((1.0 - math.asinh(math.tan(lat_r)) / math.pi) / 2.0 * n)
    return x, y


def main() -> None:
    site = json.loads((ROOT / "config" / "site.json").read_text(encoding="utf-8"))
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--radius", type=float, default=250, help="rayon autour du point d'ancrage (m)")
    ap.add_argument("--zoom-min", type=int, default=16)
    ap.add_argument("--zoom-max", type=int, default=19)
    ap.add_argument("--url", default="https://tile.openstreetmap.org/{z}/{x}/{y}.png")
    ap.add_argument("--attribution", default=site["map"].get("attribution", "© OpenStreetMap"))
    ap.add_argument("--dry-run", action="store_true", help="compte les tuiles sans rien télécharger")
    args = ap.parse_args()

    lat, lon = site["anchor"]["lat"], site["anchor"]["lon"]
    dlat = args.radius / 111_320
    dlon = args.radius / (111_320 * math.cos(math.radians(lat)))
    jobs = []
    for z in range(args.zoom_min, args.zoom_max + 1):
        x0, y0 = tile_xy(lat + dlat, lon - dlon, z)
        x1, y1 = tile_xy(lat - dlat, lon + dlon, z)
        jobs += [(z, x, y) for x in range(x0, x1 + 1) for y in range(y0, y1 + 1)]
    print(f"{len(jobs)} tuiles (zooms {args.zoom_min} à {args.zoom_max}, rayon {args.radius:.0f} m)")
    if len(jobs) > MAX_TILES and "openstreetmap.org" in args.url:
        sys.exit(f"Plus de {MAX_TILES} tuiles : réduisez --radius ou --zoom-max (politique d'usage OSM).")
    if args.dry_run:
        return

    done = 0
    for z, x, y in jobs:
        path = OUT / str(z) / str(x) / f"{y}.png"
        if path.exists():
            continue
        req = urllib.request.Request(args.url.format(z=z, x=x, y=y),
                                     headers={"User-Agent": "TSYP14-LivingMap-CommandPost/1.0 (carte hors ligne de demo)"})
        try:
            with urllib.request.urlopen(req, timeout=15) as r:
                data = r.read()
        except OSError as e:
            print(f"  échec {z}/{x}/{y} : {e}")
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        done += 1
        time.sleep(0.3)
    (OUT / "manifest.json").write_text(encoding="utf-8", data=json.dumps({
        "attribution": args.attribution, "min_zoom": args.zoom_min, "max_zoom": args.zoom_max,
        "center": [lat, lon], "radius_m": args.radius, "tiles": len(jobs),
        "downloaded_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }, ensure_ascii=False, indent=2))
    print(f"{done} tuiles téléchargées dans {OUT.relative_to(ROOT)} ; le dashboard les utilisera hors ligne.")


if __name__ == "__main__":
    main()
