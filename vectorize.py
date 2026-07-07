"""Vectorize forest-browning anomalies into newline-delimited GeoJSON (for tippecanoe).

For each date it reconstructs the 2D anomaly raster, aggregates the score per coarse
cell (browning and greening summed independently — no sign cancellation), and emits
GeoJSON Features (WGS84), one per line, with properties:
    d = date index (chronological, matches the frontend slider)
    b = diverging bucket 1..12 (1 = severe browning … 12 = severe greening); 0 = data-coverage
Anomalies are emitted as Points (cell centroids → rendered as min-radius circles so
they survive at low zoom); the b=0 coverage footprint is emitted as dissolved polygons.

Usage:
    python vectorize.py OUT.ndjson [date_idx ...]      # specific dates
    python vectorize.py OUT.ndjson                     # all dates
Reads data from $FOREST_BROWNING_DATA_DIR (default ./data).
"""
import json
import os
import sys
import time

import numpy as np
import zarr
from rasterio.crs import CRS
from rasterio.features import shapes
from rasterio.transform import from_bounds
from rasterio.warp import transform, transform_geom

REF_LEFT, REF_BOTTOM, REF_RIGHT, REF_TOP = 2474090.0, 1065110.0, 2851370.0, 1310530.0
REF_WIDTH = 37728
# Diverging anomaly scale: browning (−) ↔ greening (+). |score| < ANOM_THRESH is
# "normal" and not drawn; values are bucketed across [-DIV_V, +DIV_V].
DIV_V = 7.0
ANOM_THRESH = 1.5
DIV_LEVELS = int(os.environ.get("DIV_LEVELS", "12"))

DATA_DIR = os.environ.get("FOREST_BROWNING_DATA_DIR", "data")

print("Loading forest mask...", flush=True)
_mask = np.load(f"{DATA_DIR}/forest_mask.npy")
_flat = np.flatnonzero(_mask == 1)
del _mask
_rows = (_flat // REF_WIDTH).astype(np.int32)
_cols = (_flat % REF_WIDTH).astype(np.int32)
del _flat
ROW0, ROW1 = int(_rows.min()), int(_rows.max())
COL0, COL1 = int(_cols.min()), int(_cols.max())
CROP_H, CROP_W = ROW1 - ROW0 + 1, COL1 - COL0 + 1
FR = _rows - ROW0
FC = _cols - COL0
del _rows, _cols

_res = (REF_RIGHT - REF_LEFT) / REF_WIDTH
CROP_LEFT = REF_LEFT + COL0 * _res
CROP_RIGHT = REF_LEFT + (COL1 + 1) * _res
CROP_TOP = REF_TOP - ROW0 * _res
CROP_BOTTOM = REF_TOP - (ROW1 + 1) * _res
TRANSFORM = from_bounds(CROP_LEFT, CROP_BOTTOM, CROP_RIGHT, CROP_TOP, CROP_W, CROP_H)
SRC_CRS, DST_CRS = CRS.from_epsg(2056), CRS.from_epsg(4326)

_psx = (CROP_RIGHT - CROP_LEFT) / CROP_W
_psy = (CROP_TOP - CROP_BOTTOM) / CROP_H

# Multi-resolution colour polygons. Each web-mercator zoom is served polygons
# block-downsampled to roughly its tile resolution and tagged with per-feature
# tippecanoe min/maxzoom, so the colour stays VISIBLE and correctly sized at EVERY
# zoom — a single 80 m anomaly never drops out at low zoom, and never needs "dots".
# Downsampling is sign-separated MAX (most extreme browning AND greening kept
# independently per cell), so − and + never average away and peaks survive.
MAXZOOM = int(os.environ.get("MAXZOOM", "11"))
K = int(os.environ.get("DIV_K", "6"))    # diverging colour buckets per sign
# (coarsen px ≈ 10 m × px, minzoom, maxzoom). Coarse cells quantized into a few value
# bands merge into BIG continuous colour areas (a clean choropleth, not 80 m speckle).
# Finest ~320 m shows at z9–z11; each coarser step one zoom lower, to ~10 km at z3-4.
LEVELS = [
    (32,    9, MAXZOOM),   # ~320 m → z9..z11
    (64,    8,  8),        # ~640 m
    (128,   7,  7),        # ~1.3 km
    (256,   6,  6),        # ~2.6 km
    (512,   5,  5),        # ~5 km
    (1024,  3,  4),        # ~10 km
]


def _level_transform(C, ch2, cw2):
    return from_bounds(CROP_LEFT, CROP_TOP - ch2 * C * _psy,
                       CROP_LEFT + cw2 * C * _psx, CROP_TOP, cw2, ch2)


# Data-extent footprint = "all data / 0 = white": every valid observation, dissolved
# coarse, emitted as b == 0 and drawn (faint white) under the colour polygons at all
# zooms. Absence of data stays transparent (no feature).
COVERSEN = int(os.environ.get("COVERSEN", "64"))
CHC, CWC = CROP_H // COVERSEN, CROP_W // COVERSEN
COVER_TRANSFORM = _level_transform(COVERSEN, CHC, CWC)

# Restrict to the growing season — winter dates are dominated by snow/dormancy
# (hundreds of thousands of spurious "anomaly" polygons), not forest browning.
SEASON_MONTHS = {int(m) for m in os.environ.get("SEASON_MONTHS", "5,6,7,8,9,10").split(",") if m.strip()}

g = zarr.open_group(f"{DATA_DIR}/ndvi_dataset_spatial.zarr", mode="r")
SCORES = g["anomaly_scores"]
_dates = np.array([d if isinstance(d, str) else d.decode("utf-8") for d in g["dates"][:]])
_order = np.argsort(_dates, kind="stable")          # chronological
_sorted = _dates[_order]
_keep = np.array([int(s[5:7]) in SEASON_MONTHS for s in _sorted], dtype=bool)
SEL_ROWS = _order[_keep]        # zarr rows, chronological, growing-season only
DATES = _sorted[_keep]          # selected date strings (matches app.py /dates)


def _anomaly_grid(fr, fc, sc, bm, gm, C):
    """Sign-separated block-MAX over the native forest grid at coarsening C → a
    diverging bucket grid: b 1..K browning (light→dark), K+1..2K greening, 0 = none.
    Keeps the most extreme browning AND greening independently per cell."""
    ch2, cw2 = CROP_H // C, CROP_W // C
    n = ch2 * cw2
    brown = np.zeros(n, dtype=np.float32)
    green = np.zeros(n, dtype=np.float32)
    if bm.any():
        rb, cb = fr[bm] // C, fc[bm] // C
        ok = (rb < ch2) & (cb < cw2)
        np.maximum.at(brown, (rb[ok] * cw2 + cb[ok]).astype(np.int64), -sc[bm][ok])
    if gm.any():
        rg, cg = fr[gm] // C, fc[gm] // C
        ok = (rg < ch2) & (cg < cw2)
        np.maximum.at(green, (rg[ok] * cw2 + cg[ok]).astype(np.int64), sc[gm][ok])
    grid = np.zeros(n, dtype=np.uint8)
    ub = (brown > 0) & ((green <= 0) | (brown >= green))     # browning dominates
    ug = (green > 0) & ~ub
    span = DIV_V - ANOM_THRESH
    grid[ub] = (1 + np.minimum(K - 1, (np.clip((brown[ub] - ANOM_THRESH) / span, 0, 1) * K).astype(np.int32))).astype(np.uint8)
    grid[ug] = (K + 1 + np.minimum(K - 1, (np.clip((green[ug] - ANOM_THRESH) / span, 0, 1) * K).astype(np.int32))).astype(np.uint8)
    return grid.reshape(ch2, cw2), ch2, cw2


def vectorize_date(date_idx: int):
    """Yield GeoJSON Features (WGS84) for one selected date: a faint white data-extent
    footprint (b=0) plus diverging colour polygons (b 1..2K) re-polygonized per zoom
    level, each tagged with tippecanoe min/maxzoom."""
    d = int(date_idx)
    col = SCORES[int(SEL_ROWS[date_idx]), :].astype(np.float32)
    valid = ~np.isnan(col)
    if not valid.any():
        return

    # 1) "all data / 0 = white": every valid observation, dissolved coarse, shown at
    #    all zooms under the colour polygons. Absence of data → no feature → transparent.
    rrc, ccc = FR[valid] // COVERSEN, FC[valid] // COVERSEN
    okc = (rrc < CHC) & (ccc < CWC)
    covgrid = (np.bincount((rrc[okc] * CWC + ccc[okc]).astype(np.int64), minlength=CHC * CWC) > 0)
    covgrid = covgrid.astype(np.uint8).reshape(CHC, CWC)
    for geom, _ in shapes(covgrid, mask=covgrid > 0, transform=COVER_TRANSFORM):
        yield {"type": "Feature", "properties": {"d": d, "b": 0},
               "tippecanoe": {"minzoom": 3, "maxzoom": MAXZOOM},
               "geometry": transform_geom(SRC_CRS, DST_CRS, geom)}

    # 2) diverging colour polygons, re-polygonized at each zoom's resolution.
    fr, fc, sc = FR[valid], FC[valid], col[valid]
    bm, gm = sc <= -ANOM_THRESH, sc >= ANOM_THRESH
    if not (bm.any() or gm.any()):
        return
    for C, zmin, zmax in LEVELS:
        grid, ch2, cw2 = _anomaly_grid(fr, fc, sc, bm, gm, C)
        if not grid.any():
            continue
        tr = _level_transform(C, ch2, cw2)
        tip = {"minzoom": zmin, "maxzoom": zmax}
        for geom, val in shapes(grid, mask=grid > 0, transform=tr):
            yield {"type": "Feature", "properties": {"d": d, "b": int(val)},
                   "tippecanoe": tip,
                   "geometry": transform_geom(SRC_CRS, DST_CRS, geom)}


def main():
    out_path = sys.argv[1]
    idxs = [int(a) for a in sys.argv[2:]] or list(range(len(DATES)))
    # Sidecar consumed by app.py /dates, so the slider always matches the tiles.
    with open("dates.json", "w", encoding="utf-8") as f:
        json.dump(list(DATES), f)
    print(f"{len(DATES)} growing-season dates ({DATES[0]} … {DATES[-1]}); wrote dates.json", flush=True)
    n_feat = 0
    with open(out_path, "w", encoding="utf-8") as f:
        for date_idx in idxs:
            t0 = time.time()
            c = 0
            for feat in vectorize_date(date_idx):
                f.write(json.dumps(feat))
                f.write("\n")
                c += 1
            n_feat += c
            print(f"date {date_idx:4d} ({DATES[date_idx]}): {c:>7,} polygons "
                  f"in {time.time()-t0:5.1f}s", flush=True)
    size = os.path.getsize(out_path)
    print(f"TOTAL {n_feat:,} features, {size/1e6:.2f} MB -> {out_path}", flush=True)


if __name__ == "__main__":
    main()
