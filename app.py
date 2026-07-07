"""Forest-browning experiment hub.

Serves several rendering experiments that share one date axis (the 650
growing-season dates, chronological — index `d` matches across all variants):

  /                         landing page linking the experiments
  /exp/<name>               an experiment page (static/exp/<name>.html)

Data / tile endpoints used by the experiments:
  /dates                    {"dates": [...650 ISO strings]}
  /switzerland              country outline GeoJSON
  /config                   {colors, vmin, vmax} for the raster colormap
  /anomalies.pmtiles        single-file VECTOR tiles (MVT; props d, b)  [pmtiles vector]
  /tiles/{d}/{z}/{x}/{y}.png  on-the-fly RASTER tile for date d         [original / cesium / pmtiles raster]
  /data/{path}              range-enabled passthrough into /data        [reading the zarr]

The raster tiles are generated on demand (no startup precompute) and serialized
to stay within memory; the vector archive is pre-baked (build_tiles.sh).
"""
import math
import os
import shutil
import threading
from collections import OrderedDict
from functools import lru_cache
from io import BytesIO
from pathlib import Path

import duckdb
import geopandas as gpd
import matplotlib
import matplotlib.colors
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import rasterio
import zarr
from fastapi import Body, FastAPI, HTTPException
from fastapi.responses import FileResponse, Response
from PIL import Image
from shapely.geometry import Point, shape
from shapely.prepared import prep
from rasterio.coords import BoundingBox
from rasterio.crs import CRS
from rasterio.enums import Resampling
from rasterio.transform import from_bounds
from rasterio.features import shapes as rio_shapes
from rasterio.warp import reproject, transform_bounds, transform_geom, Resampling as WarpRes
from rasterio.windows import from_bounds as window_from_bounds

matplotlib.use("Agg")

_data_dir            = os.environ["FOREST_BROWNING_DATA_DIR"]
FOREST_MASK          = f"{_data_dir}/forest_mask.npy"
SPATIAL_DATASET_ZARR = f"{_data_dir}/ndvi_dataset_spatial.zarr"
REF_BBOX  = BoundingBox(left=2474090.0, bottom=1065110.0, right=2851370.0, top=1310530.0)
REF_WIDTH = 37728

STATIC_DIR     = Path(__file__).parent / "static"
DATA_ROOT      = Path(_data_dir)
COG_CACHE_DIR  = Path(__file__).parent / "cog_cache"
TILE_CACHE_DIR = Path(__file__).parent / "tile_cache"
COG_CACHE_DIR.mkdir(exist_ok=True)
TILE_CACHE_DIR.mkdir(exist_ok=True)

SCORE_THRESHOLD   = -1.5
VMIN, VMAX        = -7.0, -1.5
TILE_SIZE         = 256
WEB_MERCATOR_HALF = 20037508.342789244
TARGET_ZOOM       = int(os.environ.get("TARGET_ZOOM", "14"))
SEASON_MONTHS     = {int(m) for m in os.environ.get("SEASON_MONTHS", "5,6,7,8,9,10").split(",") if m.strip()}

QUANT_NODATA, QUANT_CLOUD, QUANT_BIN_LO, QUANT_BIN_HI = 0, 1, 2, 255
QUANT_RANGE = QUANT_BIN_HI - QUANT_BIN_LO

PMTILES_CANDIDATES = [DATA_ROOT / "anomalies.pmtiles", Path(__file__).parent / "anomalies.pmtiles"]
CELLS_CANDIDATES = [DATA_ROOT / "cells.parquet", Path(__file__).parent / "cells.parquet"]

app = FastAPI()

# DuckDB over the cell aggregates, for the drawn-region time series.
_duck = duckdb.connect()
_duck_lock = threading.Lock()

# Region-query source. The /data bucket mount is high-latency, so querying the 200 m
# cells directly off it re-scans for >240 s. We copy the parquet to fast local disk once
# at startup and query that (~1-10 s). CELLS_IN_MEMORY=1 additionally pins it into RAM
# (~200 ms, ~8 GB). _CELLS_SRC is the FROM clause used by the queries: the table name
# "cells" (in-memory) or "read_parquet('<local-path>')".
_CELLS_SRC = None
_CELLS_INFO = ""


def _load_cells():
    global _CELLS_SRC, _CELLS_INFO
    p = next((c for c in CELLS_CANDIDATES if c.exists()), None)   # /data 200m preferred, else baked 1km
    if p is None:
        _CELLS_SRC, _CELLS_INFO = None, "none"
        print("[cells] no parquet found", flush=True)
        return
    # The /data bucket mount is high-latency: DuckDB's random reads over it re-scan for
    # >240 s, while the baked 1 km query (local /app disk) is ~0.85 s. So copy the parquet
    # off the mount to the fast local fs ONCE at startup, then query the local copy.
    try:
        if DATA_ROOT.resolve() in p.resolve().parents:
            local = Path(__file__).parent / "cells_active.parquet"
            if not (local.exists() and local.stat().st_size == p.stat().st_size):
                print(f"[cells] copying {p} ({p.stat().st_size/1e9:.2f} GB) to local disk...", flush=True)
                shutil.copy2(str(p), str(local))
            p = local
    except Exception as e:
        print(f"[cells] local copy failed ({e}); querying {p} directly", flush=True)
    # Optional: pin into RAM for ~200 ms queries (needs ~8 GB; off by default on the 16 GB box).
    if os.environ.get("CELLS_IN_MEMORY") == "1":
        try:
            _duck.execute(
                "CREATE TABLE cells AS SELECT lon, lat, date, sum_score, "
                "valid_count::SMALLINT AS valid_count, anom_count::SMALLINT AS anom_count, "
                "sum_pos, cnt_pos::SMALLINT AS cnt_pos, sum_neg, cnt_neg::SMALLINT AS cnt_neg "
                f"FROM read_parquet('{p.as_posix()}')")
            _CELLS_SRC, _CELLS_INFO = "cells", "in-memory"
            print("[cells] loaded into memory", flush=True)
            return
        except Exception as e:
            print(f"[cells] in-memory load failed ({e}); querying on local disk", flush=True)
    _CELLS_SRC = f"read_parquet('{p.as_posix()}')"
    _CELLS_INFO = f"local-disk {p.name}"
    print(f"[cells] querying {p}", flush=True)


_load_cells()


def _mercator_pixel_resolution(z):
    return (WEB_MERCATOR_HALF * 2) / (TILE_SIZE * 2 ** z)


def _snap_to_mercator_grid(left, bottom, right, top, pr):
    al = math.floor((left + WEB_MERCATOR_HALF) / pr) * pr - WEB_MERCATOR_HALF
    ar = math.ceil((right + WEB_MERCATOR_HALF) / pr) * pr - WEB_MERCATOR_HALF
    at = WEB_MERCATOR_HALF - math.floor((WEB_MERCATOR_HALF - top) / pr) * pr
    ab = WEB_MERCATOR_HALF - math.ceil((WEB_MERCATOR_HALF - bottom) / pr) * pr
    return al, ab, ar, at


# Startup: forest mask geometry
print("Loading forest mask...", flush=True)
_mask = np.load(str(FOREST_MASK))
_flat = np.flatnonzero(_mask == 1)
del _mask
_rows = (_flat // REF_WIDTH).astype(np.int32)
_cols = (_flat % REF_WIDTH).astype(np.int32)
del _flat
ROW0, ROW1 = int(_rows.min()), int(_rows.max())
COL0, COL1 = int(_cols.min()), int(_cols.max())
CROP_H, CROP_W = ROW1 - ROW0 + 1, COL1 - COL0 + 1
FOREST_ROWS = _rows - ROW0
FOREST_COLS = _cols - COL0
del _rows, _cols
_res = (REF_BBOX.right - REF_BBOX.left) / REF_WIDTH
CROP_LEFT   = REF_BBOX.left + COL0 * _res
CROP_RIGHT  = REF_BBOX.left + (COL1 + 1) * _res
CROP_TOP    = REF_BBOX.top - ROW0 * _res
CROP_BOTTOM = REF_BBOX.top - (ROW1 + 1) * _res

# Dates: growing-season only, chronological — index d matches the vector tiles.
print("Opening zarr dataset...", flush=True)
_ds = zarr.open_group(str(SPATIAL_DATASET_ZARR), mode="r")
SCORES = _ds["anomaly_scores"]
_raw = np.array([d if isinstance(d, str) else d.decode("utf-8") for d in _ds["dates"][:]])
_order = np.argsort(_raw, kind="stable")
_sorted = _raw[_order]
_keep = np.array([int(s[5:7]) in SEASON_MONTHS for s in _sorted], dtype=bool)
SEL_ROWS = _order[_keep]
DATES = pd.to_datetime(_sorted[_keep])
print(f"{len(DATES)} growing-season dates ({DATES[0].date()} → {DATES[-1].date()}).", flush=True)

# Diverging colormap over the anomaly score [-DIV_V, +DIV_V]: browning (−) in
# orange/brown, normal (~0) cream, greening (+) in teal — matches the legend.
DIV_V       = 7.0     # colormap spans [-DIV_V, +DIV_V]
ANOM_THRESH = 1.5     # |score| below this is "normal" and not drawn
COV_ALPHA   = int(os.environ.get("COV_ALPHA", "0"))   # faint-white "data present" extent (0 = off)
DIV_LEVELS  = 12      # number of diverging colour buckets (vector)
_cmap = matplotlib.colors.LinearSegmentedColormap.from_list("div", [
    "#5a2806", "#a85410", "#d98c3a", "#f0c79a", "#f3ede2",
    "#bfe3db", "#6cbcab", "#2f8d7e", "#0b5f54"])
HEX_COLORS = [matplotlib.colors.to_hex(_cmap(i / 255)) for i in range(256)]
CMAP_RGB = np.array([[int(c[1:3], 16), int(c[3:5], 16), int(c[5:7], 16)] for c in HEX_COLORS], dtype=np.uint8)

# Raster severity bands (sign-separated). Each pixel carries a browning severity AND
# a greening severity, both 1..255 over |score| in [ANOM_THRESH, DIV_V] (0 = none).
# Downsampling takes the MAX per band, so a single anomalous 10 m pixel survives to
# the lowest zoom and browning/greening never cancel each other out.
# Precompute severity → diverging RGB for each band.
_sev_mag = ANOM_THRESH + (np.arange(256, dtype=np.float32) - 1.0) / 254.0 * (DIV_V - ANOM_THRESH)
_brown_idx = np.clip((-_sev_mag + DIV_V) / (2 * DIV_V), 0.0, 1.0)   # browning score = -mag
_green_idx = np.clip(( _sev_mag + DIV_V) / (2 * DIV_V), 0.0, 1.0)   # greening score = +mag
BROWN_RGB = CMAP_RGB[np.clip((_brown_idx * 255).astype(np.int32), 0, 255)]
GREEN_RGB = CMAP_RGB[np.clip((_green_idx * 255).astype(np.int32), 0, 255)]
RASTER_BASE_ZOOM = int(os.environ.get("RASTER_BASE_ZOOM", "13"))    # ~19 m native base
RASTER_MIN_ZOOM = 3


def _score_to_bucket(mean):
    """Mean score per cell → diverging bucket 1..DIV_LEVELS (0 = normal/no data)."""
    out = np.zeros(mean.shape, dtype=np.uint8)
    sig = (~np.isnan(mean)) & (np.abs(mean) >= ANOM_THRESH)
    t = np.clip((mean[sig] + DIV_V) / (2 * DIV_V), 0.0, 1.0)
    out[sig] = (1 + np.minimum(DIV_LEVELS - 1, (t * DIV_LEVELS).astype(np.int32))).astype(np.uint8)
    return out

print("Loading Switzerland outline...", flush=True)
_gdf = gpd.read_file(Path(__file__).parent / "data" / "N2020_Revision_BiogeoRegion.shp")
CH_GEOJSON = _gdf.dissolve()[["geometry"]].to_crs(epsg=4326).to_json()
del _gdf

# Live "polygonize the zarr → GeoJSON" for a date (coarsened to ~160 m, cached).
# Powers the Cesium and MapLibre+Zarr demos: fast, and genuinely derived from the
# zarr at request time (vs the pre-baked vector PMTiles).
NBUCKETS_GJ = int(os.environ.get("NBUCKETS", "2"))
_psx = (CROP_RIGHT - CROP_LEFT) / CROP_W
_psy = (CROP_TOP - CROP_BOTTOM) / CROP_H
GEOJSON_CACHE_DIR = Path(__file__).parent / "geojson_cache"
GEOJSON_CACHE_DIR.mkdir(exist_ok=True)
_GJ_SRC_CRS, _GJ_DST_CRS = CRS.from_epsg(2056), CRS.from_epsg(4326)


def _date_geojson(d, coarsen):
    ch2, cw2 = CROP_H // coarsen, CROP_W // coarsen
    tr = from_bounds(CROP_LEFT, CROP_TOP - ch2 * coarsen * _psy,
                     CROP_LEFT + cw2 * coarsen * _psx, CROP_TOP, cw2, ch2)
    col = SCORES[int(SEL_ROWS[d]), :].astype(np.float32)
    valid = ~np.isnan(col)
    feats = []
    if valid.any():
        rr = (FOREST_ROWS[valid] // coarsen).astype(np.int64)
        cc = (FOREST_COLS[valid] // coarsen).astype(np.int64)
        ok = (rr < ch2) & (cc < cw2)
        cid = rr[ok] * cw2 + cc[ok]
        sc = col[valid][ok]
        ncell = ch2 * cw2
        # Sign-separated: browning and greening summed independently so they never
        # cancel; the dominant sign per valid pixel sets the cell value.
        scnt = np.bincount(cid, minlength=ncell)
        sb = np.bincount(cid, weights=np.where(sc <= -ANOM_THRESH, sc, 0.0).astype(np.float64), minlength=ncell)
        sg = np.bincount(cid, weights=np.where(sc >= ANOM_THRESH, sc, 0.0).astype(np.float64), minlength=ncell)
        nz = scnt > 0
        bmag = np.zeros(ncell, dtype=np.float32)
        gmag = np.zeros(ncell, dtype=np.float32)
        bmag[nz] = (-sb[nz] / scnt[nz]).astype(np.float32)
        gmag[nz] = (sg[nz] / scnt[nz]).astype(np.float32)
        val = np.where(bmag >= gmag, -bmag, gmag).astype(np.float32)
        val[~nz] = np.nan
        coarse = _score_to_bucket(val).reshape(ch2, cw2)
        for geom, val in rio_shapes(coarse, mask=coarse > 0, transform=tr):
            feats.append({"type": "Feature", "properties": {"b": int(val)},
                          "geometry": transform_geom(_GJ_SRC_CRS, _GJ_DST_CRS, geom)})
    return {"type": "FeatureCollection", "features": feats}


print("Ready.", flush=True)


# Raster engine: two sign-separated severity bands (browning, greening), reprojected
# to a web-mercator base zoom with MAX resampling, then a numpy MAX-pyramid down to
# RASTER_MIN_ZOOM. MAX downsampling keeps a single anomalous 10 m pixel visible (as
# one pixel) at every zoom, and the two bands keep − and + independent so a browning
# and a greening pixel in the same block never average each other away.
_base_gen_semaphore = threading.Semaphore(int(os.environ.get("COG_GEN_CONCURRENCY", "1")))
_pyr_cache: "OrderedDict[int, tuple]" = OrderedDict()
_pyr_cache_lock = threading.Lock()
_pyr_build_locks: dict[int, threading.Lock] = {}
PYR_CACHE_MAX = int(os.environ.get("RASTER_PYRAMID_CACHE", "2"))


def _maxpool2(a):
    h, w = a.shape
    h2, w2 = h // 2, w // 2
    if h2 < 1 or w2 < 1:
        return a[:1, :1].copy()
    return a[:h2 * 2, :w2 * 2].reshape(h2, 2, w2, 2).max(axis=(1, 3))


def _build_pyramid(date_idx):
    """Two MAX-resampled severity bands at RASTER_BASE_ZOOM + a numpy MAX-pyramid up
    to RASTER_MIN_ZOOM. Returns (levels, left, top): levels[z] = (brown, green) and
    (left, top) is the shared mercator origin of every level."""
    col = SCORES[int(SEL_ROWS[date_idx]), :].astype(np.float32)
    finite = ~np.isnan(col)
    src_crs, dst_crs = CRS.from_epsg(2056), CRS.from_epsg(3857)
    src_tr = from_bounds(CROP_LEFT, CROP_BOTTOM, CROP_RIGHT, CROP_TOP, width=CROP_W, height=CROP_H)
    sl, sb, sr, st = transform_bounds(src_crs, dst_crs, CROP_LEFT, CROP_BOTTOM, CROP_RIGHT, CROP_TOP)
    pr = _mercator_pixel_resolution(RASTER_BASE_ZOOM)
    dl, db, dr, dt = _snap_to_mercator_grid(sl, sb, sr, st, pr)
    dw, dh = int(round((dr - dl) / pr)), int(round((dt - db) / pr))
    dst_tr = from_bounds(dl, db, dr, dt, dw, dh)
    base = []
    for browning in (True, False):
        m = finite & ((col <= -ANOM_THRESH) if browning else (col >= ANOM_THRESH))
        src = np.zeros((CROP_H, CROP_W), dtype=np.uint8)
        if m.any():
            mag = (-col[m] if browning else col[m]) - ANOM_THRESH
            sev = np.clip(mag / (DIV_V - ANOM_THRESH), 0.0, 1.0)
            src[FOREST_ROWS[m], FOREST_COLS[m]] = (1 + sev * 254).astype(np.uint8)
        dst = np.zeros((dh, dw), dtype=np.uint8)
        reproject(source=src, destination=dst, src_transform=src_tr, src_crs=src_crs,
                  dst_transform=dst_tr, dst_crs=dst_crs, src_nodata=0, dst_nodata=0,
                  resampling=WarpRes.max, num_threads=4)
        del src
        base.append(dst)
    # coverage band: 1 wherever any valid (finite) pixel landed → the high-resolution
    # "data present" extent, MAX-pyramided alongside the two severity bands. Only the
    # baked hi-res raster needs it (COV_ALPHA>0); the live on-the-fly raster skips it.
    cov = np.zeros((dh, dw), dtype=np.uint8)
    if COV_ALPHA > 0:
        src_cov = np.zeros((CROP_H, CROP_W), dtype=np.uint8)
        src_cov[FOREST_ROWS[finite], FOREST_COLS[finite]] = 1
        reproject(source=src_cov, destination=cov, src_transform=src_tr, src_crs=src_crs,
                  dst_transform=dst_tr, dst_crs=dst_crs, src_nodata=0, dst_nodata=0,
                  resampling=WarpRes.max, num_threads=4)
        del src_cov
    levels = {RASTER_BASE_ZOOM: (base[0], base[1], cov)}
    b, g, c = base[0], base[1], cov
    for z in range(RASTER_BASE_ZOOM - 1, RASTER_MIN_ZOOM - 1, -1):
        b, g, c = _maxpool2(b), _maxpool2(g), _maxpool2(c)
        levels[z] = (b, g, c)
    return levels, dl, dt


def _get_pyramid(date_idx):
    with _pyr_cache_lock:
        if date_idx in _pyr_cache:
            _pyr_cache.move_to_end(date_idx)
            return _pyr_cache[date_idx]
        lock = _pyr_build_locks.setdefault(date_idx, threading.Lock())
    with lock:                                   # one build per date, even concurrently
        with _pyr_cache_lock:
            if date_idx in _pyr_cache:
                _pyr_cache.move_to_end(date_idx)
                return _pyr_cache[date_idx]
        with _base_gen_semaphore:                # bound peak memory across dates
            pyr = _build_pyramid(date_idx)
        with _pyr_cache_lock:
            _pyr_cache[date_idx] = pyr
            _pyr_cache.move_to_end(date_idx)
            while len(_pyr_cache) > PYR_CACHE_MAX:
                _pyr_cache.popitem(last=False)
        return pyr


def _tile_bounds_3857(z, x, y):
    n = 2 ** z
    ts = (WEB_MERCATOR_HALF * 2) / n
    minx = x * ts - WEB_MERCATOR_HALF
    maxy = WEB_MERCATOR_HALF - y * ts
    return minx, maxy - ts, minx + ts, maxy


def _sample_level(arr, c0, c1, r0, r1, n=TILE_SIZE):
    """Nearest-sample the fractional pixel window [c0,c1)×[r0,r1) of arr into n×n;
    out-of-bounds reads as 0 (transparent)."""
    xs = (c0 + (np.arange(n) + 0.5) * (c1 - c0) / n).astype(np.int64)
    ys = (r0 + (np.arange(n) + 0.5) * (r1 - r0) / n).astype(np.int64)
    out = np.zeros((n, n), dtype=arr.dtype)
    vx = (xs >= 0) & (xs < arr.shape[1])
    vy = (ys >= 0) & (ys < arr.shape[0])
    if vx.any() and vy.any():
        out[np.ix_(vy, vx)] = arr[np.ix_(ys[vy], xs[vx])]
    return out


def _data_to_rgba(brown, green, cov=None):
    h, w = brown.shape
    rgba = np.zeros((h, w, 4), dtype=np.uint8)
    bp, gp = brown > 0, green > 0
    use_b = bp & (~gp | (brown >= green))        # stronger severity wins; ties → browning
    use_g = gp & ~use_b
    if cov is not None and COV_ALPHA > 0:        # faint white "data present" extent (high-res)
        cm = (cov > 0) & ~bp & ~gp
        if cm.any():
            rgba[cm, :3] = 255
            rgba[cm, 3] = COV_ALPHA
    if use_b.any():
        rgba[use_b, :3] = BROWN_RGB[brown[use_b]]
    if use_g.any():
        rgba[use_g, :3] = GREEN_RGB[green[use_g]]
    rgba[bp | gp, 3] = 255
    return rgba


def _render_tile(date_idx, z, x, y):
    levels, left, top = _get_pyramid(date_idx)
    L = min(max(z, RASTER_MIN_ZOOM), RASTER_BASE_ZOOM)
    brown, green, _cov = levels[L]
    pr = _mercator_pixel_resolution(L)
    tminx, tminy, tmaxx, tmaxy = _tile_bounds_3857(z, x, y)
    c0, c1 = (tminx - left) / pr, (tmaxx - left) / pr
    r0, r1 = (top - tmaxy) / pr, (top - tminy) / pr
    rgba = _data_to_rgba(_sample_level(brown, c0, c1, r0, r1),
                         _sample_level(green, c0, c1, r0, r1))
    buf = BytesIO()
    Image.fromarray(rgba, "RGBA").save(buf, "PNG", compress_level=1)
    return buf.getvalue()


# Routes
@app.get("/")
def index():
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/benchmark")
def benchmark():
    return FileResponse(STATIC_DIR / "benchmark.html")


@app.get("/exp/{name}")
def experiment(name: str):
    p = (STATIC_DIR / "exp" / name).with_suffix(".html")
    if not p.is_file() or STATIC_DIR / "exp" not in p.parents:
        raise HTTPException(status_code=404, detail="unknown experiment")
    return FileResponse(p)


@app.get("/about.js")
def about_js():
    return FileResponse(STATIC_DIR / "about.js", media_type="application/javascript")


@app.get("/timeseries.js")
def timeseries_js():
    return FileResponse(STATIC_DIR / "timeseries.js", media_type="application/javascript")


@app.get("/traces.js")
def traces_js():
    return FileResponse(STATIC_DIR / "traces.js", media_type="application/javascript")


@app.get("/dates")
def dates():
    return {"dates": DATES.strftime("%Y-%m-%d").tolist()}


@app.get("/config")
def config():
    return {"colors": HEX_COLORS, "vmin": -DIV_V, "vmax": DIV_V}


@app.get("/switzerland")
def switzerland():
    return Response(CH_GEOJSON, media_type="application/geo+json")


@app.get("/anomalies/{date_idx}.geojson")
def anomalies_geojson(date_idx: int, coarsen: int = 16):
    if not (0 <= date_idx < len(DATES)):
        raise HTTPException(status_code=404, detail="date out of range")
    coarsen = max(4, min(64, coarsen))
    cache = GEOJSON_CACHE_DIR / f"{date_idx}_{coarsen}.json"
    if cache.exists():
        return FileResponse(str(cache), media_type="application/geo+json")
    import json as _json
    payload = _json.dumps(_date_geojson(date_idx, coarsen))
    cache.write_text(payload, encoding="utf-8")
    return Response(content=payload, media_type="application/geo+json")


@app.get("/anomalies.pmtiles")
def anomalies_pmtiles():
    p = next((c for c in PMTILES_CANDIDATES if c.exists()), None)
    if p is None:
        raise HTTPException(status_code=404, detail="anomalies.pmtiles not found")
    return FileResponse(str(p), media_type="application/octet-stream")


@app.get("/raster_index.json")
def raster_index():
    for c in (DATA_ROOT / "raster_index.json", Path(__file__).parent / "raster_index.json"):
        if c.exists():
            return FileResponse(str(c), media_type="application/json")
    raise HTTPException(status_code=404, detail="raster_index.json not found")


@app.get("/raster/{d}.pmtiles")
def raster_pmtiles(d: int):
    for base in (DATA_ROOT / "raster", Path(__file__).parent / "raster"):
        p = base / f"{d}.pmtiles"
        if p.exists():
            return FileResponse(str(p), media_type="application/octet-stream")
    raise HTTPException(status_code=404, detail="raster archive not found")


@app.get("/points/{d}.pmtiles")
def points_pmtiles(d: int):
    # anomaly DOTS (one vector point per pixel) for the reverse-hybrid experiment.
    for base in (DATA_ROOT / "points", Path(__file__).parent / "points"):
        p = base / f"{d}.pmtiles"
        if p.exists():
            return FileResponse(str(p), media_type="application/octet-stream")
    raise HTTPException(status_code=404, detail="points archive not found")


@app.get("/vector_index.json")
def vector_index():
    for c in (DATA_ROOT / "vector_index.json", Path(__file__).parent / "vector_index.json"):
        if c.exists():
            return FileResponse(str(c), media_type="application/json")
    raise HTTPException(status_code=404, detail="vector_index.json not found")


@app.get("/vector/{d}.pmtiles")
def vector_pmtiles(d: int):
    for base in (DATA_ROOT / "vector", Path(__file__).parent / "vector"):
        p = base / f"{d}.pmtiles"
        if p.exists():
            return FileResponse(str(p), media_type="application/octet-stream")
    raise HTTPException(status_code=404, detail="vector archive not found")


@app.get("/raster_hi_index.json")
def raster_hi_index():
    for c in (DATA_ROOT / "raster_hi_index.json", Path(__file__).parent / "raster_hi_index.json"):
        if c.exists():
            return FileResponse(str(c), media_type="application/json")
    raise HTTPException(status_code=404, detail="raster_hi_index.json not found")


@app.get("/raster_hi/{d}.pmtiles")
def raster_hi_pmtiles(d: int):
    for base in (DATA_ROOT / "raster_hi", Path(__file__).parent / "raster_hi"):
        p = base / f"{d}.pmtiles"
        if p.exists():
            return FileResponse(str(p), media_type="application/octet-stream")
    raise HTTPException(status_code=404, detail="raster-hi archive not found")


@app.get("/tiles/{date_idx}/{z}/{x}/{y}.png")
def tile(date_idx: int, z: int, x: int, y: int):
    if not (0 <= date_idx < len(DATES)):
        raise HTTPException(status_code=404, detail="date index out of range")
    if not (0 <= z <= 18 and 0 <= x < 2 ** z and 0 <= y < 2 ** z):
        raise HTTPException(status_code=400, detail="tile coords out of range")
    cached = TILE_CACHE_DIR / str(date_idx) / str(z) / str(x) / f"{y}.png"
    if cached.exists():
        return FileResponse(str(cached), media_type="image/png")
    png = _render_tile(date_idx, z, x, y)
    cached.parent.mkdir(parents=True, exist_ok=True)
    tmp = cached.with_suffix(".tmp.png")
    tmp.write_bytes(png)
    shutil.move(str(tmp), str(cached))
    return Response(content=png, media_type="image/png")


@app.post("/timeseries")
def timeseries(geom: dict = Body(...)):
    # Lasso polygon (GeoJSON) -> per-date regional aggregate, via DuckDB on the cell
    # Parquet. DuckDB does the bbox scan; shapely refines to the exact polygon. The
    # optional `method` chooses the combination: sign ∈ {all, pos, neg} × agg ∈
    # {mean, sum}, e.g. {"sign":"neg","agg":"sum"} = total browning. Returns both the
    # method `value` and the all-mean `mean_score` (kept for the simple strip).
    if _CELLS_SRC is None:
        raise HTTPException(status_code=404, detail="cells.parquet not found")
    method = geom.get("method") or {}
    sign = method.get("sign", "all")
    agg = method.get("agg", "mean")
    poly = shape(geom.get("geometry", geom))
    minx, miny, maxx, maxy = poly.bounds
    with _duck_lock:
        cells = _duck.execute(
            f"SELECT DISTINCT lon, lat FROM {_CELLS_SRC} "
            "WHERE lon BETWEEN ? AND ? AND lat BETWEEN ? AND ?",
            [minx, maxx, miny, maxy]).fetchall()
        pp = prep(poly)
        sel = [(lo, la) for lo, la in cells if pp.contains(Point(lo, la))]
        if not sel:
            return {"series": [], "n_cells": 0}
        _duck.register("sel", pd.DataFrame(sel, columns=["lon", "lat"]))
        try:
            rows = _duck.execute(
                "SELECT c.date, SUM(c.sum_score), SUM(c.valid_count), SUM(c.anom_count), "
                "SUM(c.sum_pos), SUM(c.cnt_pos), SUM(c.sum_neg), SUM(c.cnt_neg), COUNT(*) "
                f"FROM {_CELLS_SRC} c JOIN sel s ON c.lon = s.lon AND c.lat = s.lat "
                # bbox redundant with the join, but lets DuckDB prune the on-disk fallback.
                "WHERE c.lon BETWEEN ? AND ? AND c.lat BETWEEN ? AND ? "
                "GROUP BY c.date ORDER BY c.date", [minx, maxx, miny, maxy]).fetchall()
        finally:
            _duck.unregister("sel")
    series = []
    for d, ss, vc, ac, sp, cp, sn, cn, nc in rows:
        s, c = (sp, cp) if sign == "pos" else (sn, cn) if sign == "neg" else (ss, vc)
        value = (s if agg == "sum" else (s / c if c else None))
        series.append({"date": d, "value": value, "mean_score": (ss / vc if vc else None),
                       "anom_frac": (ac / vc if vc else 0.0), "valid": int(vc), "cells": int(nc)})
    return {"series": series, "n_cells": len(sel)}


_ALL_SERIES = None


@app.get("/timeseries_all")
def timeseries_all():
    # Global baseline: mean anomaly over ALL forest cells per date (fixed, cached).
    global _ALL_SERIES
    if _ALL_SERIES is None:
        if _CELLS_SRC is None:
            raise HTTPException(status_code=404, detail="cells.parquet not found")
        with _duck_lock:
            rows = _duck.execute(
                f"SELECT date, SUM(sum_score), SUM(valid_count), SUM(anom_count) "
                f"FROM {_CELLS_SRC} GROUP BY date ORDER BY date").fetchall()
        _ALL_SERIES = [{"date": d, "mean_score": (ss / vc if vc else None),
                        "anom_frac": (ac / vc if vc else 0.0), "valid": int(vc or 0)} for d, ss, vc, ac in rows]
    return {"series": _ALL_SERIES}


@app.get("/data/{path:path}")
def data_passthrough(path: str):
    # Range-enabled passthrough into /data, for the "reading the zarr" experiment.
    target = (DATA_ROOT / path).resolve()
    if DATA_ROOT.resolve() not in target.parents and target != DATA_ROOT.resolve():
        raise HTTPException(status_code=403, detail="outside data root")
    if not target.is_file():
        raise HTTPException(status_code=404, detail="not found")
    return FileResponse(str(target))
