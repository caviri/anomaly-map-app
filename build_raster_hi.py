"""Baked HIGH-ZOOM raster half of the vector+raster hybrid: per-date WebP PMTiles for
zoom 10–13, rendered at the NATIVE z13 pyramid base (~19 m). Pairs with the per-date
vector (z3–9) — the frontend shows vector at low zoom, this raster at z≥10. WebP keeps
it ~30–50% smaller than PNG; only non-empty (anomaly) tiles are stored.

Reuses app.py's sign-separated MAX-pyramid + colormap so the colours match everything
else. No server rendering at runtime — these are static tiles.

Usage:
  RASTER_BASE_ZOOM=13 FOREST_BROWNING_DATA_DIR=data PYTHONIOENCODING=utf-8 \
      python build_raster_hi.py [d0 d1]
"""
import json
import math
import os
import sys
import time
from io import BytesIO

os.environ.setdefault("FOREST_BROWNING_DATA_DIR", "data")

from PIL import Image
from pmtiles.tile import Compression, TileType, zxy_to_tileid
from pmtiles.writer import Writer

import app

MINZ, MAXZ = 10, 13
W, S, E, N = 5.8, 45.7, 10.6, 47.9
OUTDIR = os.environ.get("RASTER_HI_OUTDIR", "raster_hi")
LOSSLESS = os.environ.get("WEBP_LOSSLESS", "1") == "1"
QUALITY = int(os.environ.get("WEBP_QUALITY", "85"))
os.makedirs(OUTDIR, exist_ok=True)


def deg2tile(lon, lat, z):
    n = 2 ** z
    x = int((lon + 180.0) / 360.0 * n)
    lr = math.radians(lat)
    y = int((1.0 - math.log(math.tan(lr) + 1.0 / math.cos(lr)) / math.pi) / 2.0 * n)
    return x, y


def render_webp(levels, left, top, z, x, y):
    L = min(max(z, app.RASTER_MIN_ZOOM), app.RASTER_BASE_ZOOM)
    brown, green, cov = levels[L]
    pr = app._mercator_pixel_resolution(L)
    tminx, tminy, tmaxx, tmaxy = app._tile_bounds_3857(z, x, y)
    c0, c1 = (tminx - left) / pr, (tmaxx - left) / pr
    r0, r1 = (top - tmaxy) / pr, (top - tminy) / pr
    rgba = app._data_to_rgba(app._sample_level(brown, c0, c1, r0, r1),
                             app._sample_level(green, c0, c1, r0, r1),
                             app._sample_level(cov, c0, c1, r0, r1))
    if rgba[:, :, 3].max() == 0:
        return None
    buf = BytesIO()
    im = Image.fromarray(rgba, "RGBA")
    if LOSSLESS:
        im.save(buf, "WEBP", lossless=True, method=4)
    else:
        im.save(buf, "WEBP", quality=QUALITY, method=4)
    return buf.getvalue()


def build_one(d):
    levels, left, top = app._build_pyramid(d)
    tiles = {}
    for z in range(MINZ, MAXZ + 1):
        x0, y0 = deg2tile(W, N, z)
        x1, y1 = deg2tile(E, S, z)
        for x in range(x0, x1 + 1):
            for y in range(y0, y1 + 1):
                wp = render_webp(levels, left, top, z, x, y)
                if wp is not None:
                    tiles[(z, x, y)] = wp
    path = os.path.join(OUTDIR, f"{d}.pmtiles")
    if not tiles:
        if os.path.exists(path):
            os.remove(path)
        return 0, 0
    with open(path, "wb") as f:
        w = Writer(f)
        for (z, x, y), wp in sorted(tiles.items(), key=lambda kv: zxy_to_tileid(*kv[0])):
            w.write_tile(zxy_to_tileid(z, x, y), wp)
        w.finalize({
            "tile_type": TileType.WEBP, "tile_compression": Compression.NONE,
            "internal_compression": Compression.GZIP,
            "min_zoom": MINZ, "max_zoom": MAXZ,
            "min_lon_e7": int(W * 1e7), "min_lat_e7": int(S * 1e7),
            "max_lon_e7": int(E * 1e7), "max_lat_e7": int(N * 1e7),
            "center_zoom": 11, "center_lon_e7": int(8.2 * 1e7), "center_lat_e7": int(46.8 * 1e7),
        }, {"name": f"anomalies raster-hi {app.DATES[d].date()}"})
    return len(tiles), os.path.getsize(path)


def main():
    d0 = int(sys.argv[1]) if len(sys.argv) > 1 else 0
    d1 = int(sys.argv[2]) if len(sys.argv) > 2 else len(app.DATES) - 1
    index, t0 = [], time.time()
    for d in range(d0, d1 + 1):
        n, sz = build_one(d)
        if n:
            index.append({"d": d, "date": str(app.DATES[d].date())})
        if d % 10 == 0 or d == d1:
            el = time.time() - t0
            print(f"date {d}/{d1} ({app.DATES[d].date()}): {n} tiles, {sz/1e6:.2f} MB  "
                  f"[{el:.0f}s, {el/max(1,d-d0+1):.1f}s/date]", flush=True)
    with open("raster_hi_index.json", "w", encoding="utf-8") as f:
        json.dump(index, f)
    total = sum(os.path.getsize(os.path.join(OUTDIR, f"{e['d']}.pmtiles")) for e in index)
    print(f"DONE: {len(index)} dates -> {OUTDIR}/ ({total/1e6:.1f} MB, "
          f"webp {'lossless' if LOSSLESS else 'q'+str(QUALITY)})", flush=True)


if __name__ == "__main__":
    main()
