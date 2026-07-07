"""Per-date ANOMALY-POINT tilesets for the REVERSE hybrid (raster low zoom → dots high
zoom). One Point per anomalous pixel (|score| >= ANOM_THRESH), severity band b in 1..2K
(1..K browning, K+1..2K greening) — same scheme as the polygon vector so the colour
expression is reused. Points are emitted directly in EPSG:3857 (tippecanoe reads them
with --projection=EPSG:3857, no reprojection). The frontend renders each as a circle
sized to ~10 m. Cheaper than polygons (no vertices/dissolve) and crisp past native res.

Writes one NDJSON per date into <outdir>/; tippecanoe then tiles each → points/{d}.pmtiles.
Usage: POINTS_MINZ=11 POINTS_MAXZ=14 FOREST_BROWNING_DATA_DIR=data \
       PYTHONIOENCODING=utf-8 python build_points_perdate.py pts_ndjson [d0 d1]
"""
import json
import os
import sys
import time

os.environ.setdefault("FOREST_BROWNING_DATA_DIR", "data")

import numpy as np
from rasterio.crs import CRS
from rasterio.warp import transform as warp_tr

import app

K = int(os.environ.get("DIV_K", "6"))
MINZ = int(os.environ.get("POINTS_MINZ", "11"))
MAXZ = int(os.environ.get("POINTS_MAXZ", "14"))
THR, DIV_V = app.ANOM_THRESH, app.DIV_V
RES = (app.REF_BBOX.right - app.REF_BBOX.left) / app.REF_WIDTH      # 10 m
S2056, M3857 = CRS.from_epsg(2056), CRS.from_epsg(3857)
FMT = ('{"type":"Feature","properties":{"b":%d},'
       '"tippecanoe":{"minzoom":%d,"maxzoom":%d},'
       '"geometry":{"type":"Point","coordinates":[%.1f,%.1f]}}')


def date_ndjson(d, fh):
    col = app.SCORES[int(app.SEL_ROWS[d]), :].astype(np.float32)
    anom = (~np.isnan(col)) & (np.abs(col) >= THR)
    if not anom.any():
        return 0
    idx = np.flatnonzero(anom)
    c = col[idx]
    sev = np.clip((np.abs(c) - THR) / (DIV_V - THR), 0.0, 1.0)
    bucket = np.minimum(K - 1, (sev * K).astype(np.int32))
    b = np.where(c < 0, 1 + bucket, K + 1 + bucket).astype(np.int32).tolist()
    x2056 = app.CROP_LEFT + (app.FOREST_COLS[idx].astype(np.float64) + 0.5) * RES
    y2056 = app.CROP_TOP - (app.FOREST_ROWS[idx].astype(np.float64) + 0.5) * RES
    xs, ys = warp_tr(S2056, M3857, x2056.tolist(), y2056.tolist())     # -> EPSG:3857
    fh.write("\n".join(FMT % (b[j], MINZ, MAXZ, xs[j], ys[j]) for j in range(len(idx))))
    fh.write("\n")
    return len(idx)


def main():
    outdir = sys.argv[1]
    d0 = int(sys.argv[2]) if len(sys.argv) > 2 else 0
    d1 = int(sys.argv[3]) if len(sys.argv) > 3 else len(app.DATES) - 1
    os.makedirs(outdir, exist_ok=True)
    index, t0 = [], time.time()
    for d in range(d0, d1 + 1):
        path = os.path.join(outdir, f"{d}.ndjson")
        with open(path, "w", encoding="utf-8") as f:
            n = date_ndjson(d, f)
        if n:
            index.append({"d": d, "date": str(app.DATES[d].date())})
        else:
            os.remove(path)
        if d % 25 == 0 or d == d1:
            el = time.time() - t0
            print(f"date {d}/{d1}: {n:,} points  [{el:.0f}s, {el/max(1,d-d0+1):.1f}s/date]", flush=True)
    json.dump(index, open("points_index.json", "w"))
    print(f"DONE: {len(index)} date NDJSONs -> {outdir}/", flush=True)


if __name__ == "__main__":
    main()
