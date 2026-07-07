"""Build a RANGE of single-date raster PMTiles (for the 'pmtiles raster' experiment).

A raster PMTiles holds one z/x/y pyramid (no time), so a date range = one archive
per date, swapped client-side. Reuses the app's own tile renderer to pre-render
PNG tiles per date over Switzerland (z3..z10) into raster/{d}.pmtiles, and writes
raster_index.json listing the available dates.

Usage:
  RASTER_D0=60 RASTER_D1=80 TARGET_ZOOM=11 FOREST_BROWNING_DATA_DIR=data \
      PYTHONIOENCODING=utf-8 python build_raster_pmtiles.py
"""
import json
import math
import os
from io import BytesIO

os.environ.setdefault("FOREST_BROWNING_DATA_DIR", "data")

from PIL import Image
from pmtiles.tile import Compression, TileType, zxy_to_tileid
from pmtiles.writer import Writer

import app  # heavy startup

D0 = int(os.environ.get("RASTER_D0", "60"))
D1 = int(os.environ.get("RASTER_D1", "80"))
MINZ, MAXZ = 3, 10
W, S, E, N = 5.8, 45.7, 10.6, 47.9
OUTDIR = "raster"
os.makedirs(OUTDIR, exist_ok=True)


def deg2tile(lon, lat, z):
    n = 2 ** z
    x = int((lon + 180.0) / 360.0 * n)
    lat_r = math.radians(lat)
    y = int((1.0 - math.log(math.tan(lat_r) + 1.0 / math.cos(lat_r)) / math.pi) / 2.0 * n)
    return x, y


def is_empty(png):
    return Image.open(BytesIO(png)).getextrema()[3][1] == 0


def build_one(d):
    tiles = {}
    for z in range(MINZ, MAXZ + 1):
        x0, y0 = deg2tile(W, N, z)
        x1, y1 = deg2tile(E, S, z)
        for x in range(x0, x1 + 1):
            for y in range(y0, y1 + 1):
                png = app._render_tile(d, z, x, y)
                if not is_empty(png):
                    tiles[(z, x, y)] = png
    path = os.path.join(OUTDIR, f"{d}.pmtiles")
    if not tiles:
        # A date with no significant anomaly anywhere (e.g. a clear, cloud-only,
        # or sparse-swath date) yields an empty pyramid — the pmtiles writer can't
        # finalize that. Skip it: drop any stale archive and report zero.
        if os.path.exists(path):
            os.remove(path)
        return 0, 0
    with open(path, "wb") as f:
        w = Writer(f)
        for (z, x, y), png in sorted(tiles.items(), key=lambda kv: zxy_to_tileid(*kv[0])):
            w.write_tile(zxy_to_tileid(z, x, y), png)
        w.finalize({
            "tile_type": TileType.PNG, "tile_compression": Compression.NONE,
            "internal_compression": Compression.GZIP,
            "min_zoom": MINZ, "max_zoom": MAXZ,
            "min_lon_e7": int(W * 1e7), "min_lat_e7": int(S * 1e7),
            "max_lon_e7": int(E * 1e7), "max_lat_e7": int(N * 1e7),
            "center_zoom": 7, "center_lon_e7": int(8.2 * 1e7), "center_lat_e7": int(46.8 * 1e7),
        }, {"name": f"anomalies raster {app.DATES[d].date()}"})
    return len(tiles), os.path.getsize(path)


index = []
for d in range(D0, D1 + 1):
    n, sz = build_one(d)
    if n == 0:
        print(f"date {d} ({app.DATES[d].date()}): no anomaly tiles — skipped", flush=True)
        continue
    index.append({"d": d, "date": str(app.DATES[d].date())})
    print(f"date {d} ({app.DATES[d].date()}): {n} tiles, {sz/1e6:.2f} MB", flush=True)

with open("raster_index.json", "w", encoding="utf-8") as f:
    json.dump(index, f)
total = sum(os.path.getsize(os.path.join(OUTDIR, f"{e['d']}.pmtiles")) for e in index)
print(f"done: {len(index)} dates -> {OUTDIR}/, raster_index.json ({total/1e6:.1f} MB total)", flush=True)
