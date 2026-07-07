# AGENTS.md

Operational guide for this repository — for both humans and coding agents.

## What this is

A comparison **hub of rendering experiments** over the same Switzerland-wide
Sentinel-2 forest-browning anomalies (real data — no synthetic noise anywhere).
One backend (`app.py`) serves a landing page plus several experiment frontends,
all sharing **one date axis**: the 650 growing-season (May–Oct) dates, chronological
index `d`. (The source has all 1137 dates / 1117 unique days, 2017-04→2025-08;
winter is dropped from the tiles because it's snow/dormancy noise.)

| Experiment (`/exp/<name>`) | Stack | Data path |
|---|---|---|
| `maplibre-vector` | MapLibre + vector PMTiles | one pre-baked `anomalies.pmtiles`, client-side date filter |
| `leaflet-raster` | Leaflet + raster | on-the-fly sign-separated max-pyramid → PNG tiles per date |
| `cesium` | CesiumJS 3D + timeline | GeoJSON-from-zarr, extruded by anomaly magnitude |
| `maplibre-zarr` | MapLibre | server polygonizes the zarr per date (live GeoJSON) |
| `pmtiles-raster` | MapLibre + pmtiles.js | one raster PMTiles per date (slider-swapped) |
| `lasso` | MapLibre + Chart.js + DuckDB | draw a region → per-date time series from `cells.parquet` |

## Backend endpoints (`app.py`)

- `/`, `/exp/{name}` — hub + experiment pages (`static/`, `static/exp/`).
- `/dates` — 650 season dates · `/config` — raster colormap · `/switzerland` — outline.
- `/anomalies.pmtiles` — vector tiles (MVT; props `d` date, `b` 1–2 intensity).
- `/tiles/{d}/{z}/{x}/{y}.png` — raster tile for date `d`. Two sign-separated
  severity bands (browning, greening) reprojected with `Resampling.max` to
  `RASTER_BASE_ZOOM` (~19 m), then a numpy MAX-pyramid down to z3 — a single
  anomalous 10 m pixel survives to every zoom and − / + never cancel. Per-date
  pyramid built on demand (serialized via `COG_GEN_CONCURRENCY`, LRU `RASTER_PYRAMID_CACHE`).
- `/anomalies/{d}.geojson?coarsen=N` — live polygonize the zarr for date `d`.
- `/raster/{d}.pmtiles` + `/raster_index.json` — pre-rendered raster archives (a range).
- `POST /timeseries` — body = lasso GeoJSON polygon → `{series:[{date,mean_score,anom_frac,...}]}`,
  computed with **DuckDB** over `cells.parquet` (bbox scan) + shapely (exact polygon).
- `/data/{path}` — range-enabled passthrough into `/data`.

## Data & the `/data` bucket

The source data lives in the HF **dataset bucket** (`HF_BUCKET`), auto-mounted at
`/data` (the Space's `volumes` config; `SKIP_BUCKET_SYNC=1` keeps `sync_bucket.py`
out of the way). The Dockerfile symlinks `./data -> /data`. What the app reads:

- `ndvi_dataset_spatial.zarr` — `anomaly_scores` `[1137, 105_715_396]` float16 +
  `dates`. **Alignment is exact**: `forest_mask==1` count == scores columns ==
  105,715,396 (audited). Pixels are 10 m, EPSG:2056, mask `[24542, 37728]`.
- `forest_mask.npy` (~900 MB) — maps each scores column to a 2D pixel.
- `N2020_Revision_BiogeoRegion.{shp,...}` — outline.

Anomaly = `|score| ≥ 1.5`; NaN = no observation/cloud. The score is signed and
rendered on a **diverging colormap** over `[−7, +7]` — browning (−) in brown,
greening (+) in teal, the normal `(−1.5, +1.5)` band not drawn. The product is
overwhelmingly browning (e.g. 2018-08-27: 45 k browning px vs 423 greening, max
positive ≈ +4), so greening is real but rare. Downsampling is **sign-separated**
everywhere (block-MAX of browning AND greening kept independently) so − and + never
average away and peaks survive. Vector tiles are **multi-resolution colour polygons**:
`vectorize.py` re-polygonizes the date at one coarsening per zoom (80 m→z11 … 10 km→z3)
and tags each feature with per-feature tippecanoe `minzoom/maxzoom`, so value-coloured
fills stay visible and correctly sized at EVERY zoom (no dropping at low zoom, no dots).
`b` 1..6 = browning (light→dark brown), 7..12 = greening (light→dark teal), `b`=0 = a
faint **white** "all data / score≈0" extent footprint; absence of data = no polygon =
transparent. Frontend fill layers: browning (`b`≤6), greening (`b`≥7), coverage (`b`=0),
each toggleable. The raster keeps two severity bands and MAX-pools them, so single pixels
persist to every zoom. Coverage varies a lot per date (Sentinel-2 overpass + clouds):
~½ of dates are country-wide, ~⅓ are thin partial strips — real, not a bug.

## Build pipeline (offline; needs Docker + `rasterio zarr numpy pmtiles duckdb pyarrow shapely`)

```bash
export FOREST_BROWNING_DATA_DIR=data
COARSEN=8 DIV_LEVELS=12 MAXZOOM=11 ./build_tiles.sh anomalies.pmtiles  # vector tiles + dates.json
RASTER_D0=482 RASTER_D1=507 python build_raster_pmtiles.py            # raster/{d}.pmtiles + index (2023 drought)
python build_cells.py                                                 # cells.parquet (1 km aggregates)
```

`vectorize.py` polygonizes per date (mean-per-cell coarsen → diverging bucket → tippecanoe via
`klokantech/tippecanoe` Docker → `pmtiles.convert`). On Windows use
`MSYS_NO_PATHCONV=1` + `PYTHONIOENCODING=utf-8`. All three artifacts are baked into
the image (small enough); they can instead live in the bucket and the app prefers
the `/data` copy.

## Deploy

```powershell
pip install -U "huggingface_hub[cli]"
./deploy.ps1     # Windows   (./deploy.sh on macOS/Linux/git-bash)
```

Reads `HF_SPACE`/`HF_TOKEN` from `.env`, ensures the protected Docker Space,
prepends `hf-space-header.yml` to `README.md`, and uploads a staged file set (NOT
`hf upload . . --exclude …` — it mishandles Windows backslash paths). See
[[hf-space-deployment]]. The `.env` token is **Space-scoped** — it can't write the
bucket; data uploads need a full `hf auth login` (see [[hf-token-is-space-scoped]]).

## Conventions / gotchas

- Port 7860; `libexpat1` (apt) needed for rasterio/GDAL wheels.
- Raster tiles are slow on first hit per date (~country-wide max-pyramid build), then cached (LRU).
- Build artifacts (`*.pmtiles`, `*.parquet`, `*.ndjson`, `raster/`, caches) are
  git-ignored; the deploy staging copies the baked ones explicitly.
- Keep the `Dockerfile` dependency list in sync with `pyproject.toml`.
