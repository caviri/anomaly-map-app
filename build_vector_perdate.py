"""Per-date vector tilesets (one PMTiles per date), built from the NESTED raster
pyramid. Fixes BOTH vector problems: (1) one tileset per date → no cross-date tile
overload → dense at low zoom; (2) each coarser level is the MAX-pool of the finer
(app._build_pyramid) → nested, snapped, smooth zoom (no reflow).

Polygons are emitted directly in EPSG:3857 (the pyramid's CRS) so there is NO
per-polygon reprojection — tippecanoe reads them with `--projection=EPSG:3857`.

This writes one NDJSON per date into <outdir>/; build_vector_perdate.sh then runs
tippecanoe per file → vector/{d}.pmtiles and writes vector_index.json.

Usage:
  RASTER_BASE_ZOOM=8 MAXZOOM=11 DIV_K=6 FOREST_BROWNING_DATA_DIR=data \
      PYTHONIOENCODING=utf-8 python build_vector_perdate.py vec_ndjson [d0 d1]
"""
import json
import os
import sys
import time

os.environ.setdefault("FOREST_BROWNING_DATA_DIR", "data")

import numpy as np
from rasterio.crs import CRS
from rasterio.features import shapes
from rasterio.transform import from_bounds
from rasterio.warp import transform_geom

import app

K = int(os.environ.get("DIV_K", "6"))
MAXZOOM = int(os.environ.get("MAXZOOM", "11"))
MINZ = app.RASTER_MIN_ZOOM
BASE = app.RASTER_BASE_ZOOM
M3857, SRC2056 = CRS.from_epsg(3857), CRS.from_epsg(2056)

COVERSEN = int(os.environ.get("COVERSEN", "64"))
_psx = (app.CROP_RIGHT - app.CROP_LEFT) / app.CROP_W
_psy = (app.CROP_TOP - app.CROP_BOTTOM) / app.CROP_H
CHC, CWC = app.CROP_H // COVERSEN, app.CROP_W // COVERSEN
COVER_TR = from_bounds(app.CROP_LEFT, app.CROP_TOP - CHC * COVERSEN * _psy,
                       app.CROP_LEFT + CWC * COVERSEN * _psx, app.CROP_TOP, CWC, CHC)


def _anomaly_buckets(brown, green):
    grid = np.zeros(brown.shape, dtype=np.uint8)
    ub = (brown > 0) & ((green <= 0) | (brown >= green))
    ug = (green > 0) & ~ub
    grid[ub] = (1 + np.minimum(K - 1, (brown[ub].astype(np.int32) - 1) * K // 255)).astype(np.uint8)
    grid[ug] = (K + 1 + np.minimum(K - 1, (green[ug].astype(np.int32) - 1) * K // 255)).astype(np.uint8)
    return grid


def date_features(d):
    di = int(d)
    col = app.SCORES[int(app.SEL_ROWS[d]), :].astype(np.float32)
    valid = ~np.isnan(col)
    if not valid.any():
        return
    # white data-extent (b=0), coarse; reproject the few polygons 2056 -> 3857.
    rrc, ccc = app.FOREST_ROWS[valid] // COVERSEN, app.FOREST_COLS[valid] // COVERSEN
    ok = (rrc < CHC) & (ccc < CWC)
    cov = (np.bincount((rrc[ok] * CWC + ccc[ok]).astype(np.int64), minlength=CHC * CWC) > 0)
    cov = cov.astype(np.uint8).reshape(CHC, CWC)
    for geom, _ in shapes(cov, mask=cov > 0, transform=COVER_TR):
        yield {"type": "Feature", "properties": {"b": 0},
               "tippecanoe": {"minzoom": MINZ, "maxzoom": MAXZOOM},
               "geometry": transform_geom(SRC2056, M3857, geom)}
    # anomaly polygons from the nested pyramid, emitted directly in EPSG:3857.
    levels, left, top = app._build_pyramid(d)
    for z in range(MINZ, BASE + 1):
        grid = _anomaly_buckets(*levels[z])
        if not grid.any():
            continue
        h, w = grid.shape
        pr = app._mercator_pixel_resolution(z)
        tr = from_bounds(left, top - h * pr, left + w * pr, top, w, h)
        tip = {"minzoom": z, "maxzoom": (MAXZOOM if z == BASE else z)}
        for geom, val in shapes(grid, mask=grid > 0, transform=tr):
            yield {"type": "Feature", "properties": {"b": int(val)},
                   "tippecanoe": tip, "geometry": geom}   # already EPSG:3857


def main():
    outdir = sys.argv[1]
    d0 = int(sys.argv[2]) if len(sys.argv) > 2 else 0
    d1 = int(sys.argv[3]) if len(sys.argv) > 3 else len(app.DATES) - 1
    os.makedirs(outdir, exist_ok=True)
    index = []
    t0 = time.time()
    for d in range(d0, d1 + 1):
        feats = list(date_features(d))
        if not feats:
            continue
        with open(os.path.join(outdir, f"{d}.ndjson"), "w", encoding="utf-8") as f:
            for ft in feats:
                f.write(json.dumps(ft))
                f.write("\n")
        index.append({"d": d, "date": str(app.DATES[d].date())})
        if d % 25 == 0 or d == d1:
            el = time.time() - t0
            print(f"date {d}/{d1} ({app.DATES[d].date()}): {len(feats)} feats  "
                  f"[{el:.0f}s, {el/max(1,d-d0+1):.1f}s/date]", flush=True)
    with open("vector_index.json", "w", encoding="utf-8") as f:
        json.dump(index, f)
    with open("dates.json", "w", encoding="utf-8") as f:
        json.dump([str(x.date()) for x in app.DATES], f)
    print(f"DONE: {len(index)} date NDJSONs -> {outdir}/, vector_index.json", flush=True)


if __name__ == "__main__":
    main()
