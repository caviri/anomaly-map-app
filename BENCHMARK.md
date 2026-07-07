# Forest-Browning Map — Pipeline, Effort & Benchmark

*Reproducing and benchmarking a country-wide, 10 m, 647-date interactive forest-browning
anomaly map for Switzerland (Sentinel-2 NDVI).*

---

## 1. Executive summary

| | |
|---|---|
| **Source** | 32 GB Sentinel-2 NDVI anomaly **zarr** — 105.7 M forest pixels × 1137 dates, 10 m, EPSG:2056, float16 |
| **Output** | 4 interactive rendering approaches over the *same* data (all pre-baked, no live tile server) + a DuckDB region-dynamics workbench |
| **Code** | ~1,350 lines Python (build + serve) + ~1,700 lines JS/HTML (frontends) |
| **Compute** | ~9 h single-pass build — **dominated by the 4.7 h WebP hi-res raster** |
| **Storage** | ~3.7 GB baked artifacts + 1.8 GB region parquet (in the `/data` bucket) |
| **Dev effort** | **~15 person-days** to build · **+7.5 person-days** to turn into a measured, reproducible benchmark |

---

## 2. The source data

| Property | Value |
|---|---|
| Dataset | `ndvi_dataset_spatial.zarr` (anomaly scores) |
| Shape | `[1137 dates × 105,715,396 forest pixels]`, float16 |
| Chunking | **one chunk per date** (whole 105.7 M-pixel axis ≈ 211 MB / chunk) |
| Resolution | 10 m, EPSG:2056 (Swiss LV95) |
| On-disk size | **32 GB** |
| Growing-season dates served | 647 (May–Oct; winter dropped as snow noise) |
| Valid pixels / date | ~21 M (≈ 20 % of forest), of which ~0.9 M are \|score\| ≥ 1.5 |

> **Key constraint:** the per-date chunking means you *cannot* read a spatial sub-region
> cheaply — any region read decompresses the full 211 MB date chunk. Region analytics
> across all 647 dates would be ~136 GB of decompression per query, so everything must be
> **pre-aggregated**. This single fact drove most of the architecture.

### Hardware & method

| Component | Spec |
|---|---|
| CPU | **AMD Ryzen 9 9950X3D** — 16 cores / 32 threads |
| RAM | 61.6 GB |
| OS | Windows 11 Pro (build 26200) |
| Storage | local NVMe (zarr + artifacts on disk) |

> Build times below are **measured single-process** on this box. The per-date builds are
> embarrassingly parallel, so a 32-thread build would cut the ~9 h single-pass figure to
> roughly **30–60 min**. The region-parquet Z-order sort peaks at ~8 GB RAM.

---

## 3. Pipeline

```mermaid
flowchart LR
    Z[("ndvi_dataset_spatial.zarr<br/>32 GB · 1137×105.7M")]
    M[["forest_mask.npy"]]
    Z --> R1
    Z --> R2
    Z --> V
    Z --> C
    M --> R1 & R2 & V & C
    R1["build_raster_pmtiles.py<br/>PNG overview z3–10"]
    R2["build_raster_hi.py<br/>native WebP z10–13"]
    V["build_vector_perdate.py<br/>vector polygons z3–9"]
    C["build_cells.py<br/>200 m exact-sum cells"]
    R1 --> A1[/"raster/*.pmtiles<br/>709 MB"/]
    R2 --> A2[/"raster_hi/*.pmtiles<br/>1.82 GB"/]
    V --> A3[/"vector/*.pmtiles<br/>559 MB"/]
    C --> A4[/"cells.parquet<br/>1.8 GB · 110 M rows"/]
    A1 & A2 & A3 & A4 --> APP["app.py (FastAPI)<br/>range-serves tiles + DuckDB /timeseries"]
    APP --> F1["Hybrid (vector + WebP raster)"]
    APP --> F2["Full raster (PMTiles)"]
    APP --> F3["Original (on-the-fly COG)"]
```

---

## 4. The scripts

| Script | Lines | Role | Runtime (647 dates) |
|---|---:|---|---|
| `app.py` | 550 | FastAPI server: range-serves tiles, renders on-the-fly COG, DuckDB `/timeseries` | — |
| `vectorize.py` | 197 | Polygonize a date's pixels → GeoJSON/NDJSON | (per-date, called by builders) |
| `build_cells.py` | 149 | Aggregate zarr → 200 m exact-sum cells, Morton-sorted parquet | **~20 min** |
| `build_raster_hi.py` | 115 | Native-res WebP tiles z10–13 | **4.7 h** (measured) |
| `build_vector_perdate.py` | 112 | Per-date vector PMTiles (tippecanoe, EPSG:3857) | ~2.5 h (est.) |
| `build_raster_pmtiles.py` | 90 | PNG overview tiles z3–10 (sign-separated MAX-pyramid) | ~1.5 h (est.) |
| `deploy_nocreate.py` / `deploy_files.py` | 48 / 40 | HF upload (full / targeted, avoids `repos create` limit) | — |
| `sync_bucket.py` | 47 | Pull `/data` bucket at container start | — |
| **Frontends** | | | |
| `maplibre-vector.html` | 385 | Hybrid map: double-buffer, look-ahead prefetch, HUD, basemap, Traces | — |
| `leaflet-raster.html` | 366 | Original on-the-fly COG viewer | — |
| `pmtiles-raster.html` | 270 | Full raster map (same panel/HUD/basemap) | — |
| `traces.js` | 262 | Region-dynamics workbench (draw → DuckDB → Chart.js) | — |
| `timeseries.js` | 211 | Shared time-series strip | — |

**Totals:** ~1,348 lines Python · ~1,713 lines JS/HTML.

---

## 5. Build cost (compute)

| Pipeline | Output | Per date | Total |
|---|---|---|---|
| WebP hi-res raster (z10–13) | 1.82 GB | **25.8 s** (measured) | **4.7 h** |
| PNG overview raster (z3–10) | 709 MB | ~7 s | ~1.5 h |
| Per-date vector (tippecanoe) | 559 MB | ~14 s | ~2.5 h |
| 200 m cells parquet | 1.8 GB | (one zarr pass) | ~20 min |
| 1 km cells parquet (fallback) | 143 MB | (one zarr pass) | ~15 min |
| **One full rebuild** | **~3.7 GB** | | **≈ 9 h** (single CPU box) |

> The WebP hi-res raster is the dominant cost (≈ 50 % of compute) because it renders every
> date at native 10 m (360 tiles/date) with lossless WebP encoding.

---

## 6. Artifacts

| Artifact | Size | Count | What it is |
|---|---:|---:|---|
| `ndvi_dataset_spatial.zarr` | 32 GB | — | source (the bucket) |
| `cells.parquet` (200 m) | 1.8 GB | 110 M rows | region time-series (Z-order sorted) |
| `raster_hi/*.pmtiles` | 1.82 GB | 647 | native WebP z10–13 |
| `raster/*.pmtiles` | 709 MB | 647 | PNG overview z3–10 |
| `vector/*.pmtiles` | 559 MB | 647 | vector polygons z3–9 |
| `cells.parquet` (1 km) | 143 MB | 6.7 M rows | baked fallback |
| `anomalies.pmtiles` | 57 MB | 1 | legacy all-dates vector |

---

## 6b. By-zoom tile breakdown

Per **one date** (full Switzerland coverage), averaged over 3 mid-season dates. "tiles/date" is
the *whole* archive at that zoom; a user only loads the **viewport** subset (see §6c).

**Vector** (`vector/*.pmtiles`)
| zoom | tiles/date | KB/date | KB/tile |
|---:|---:|---:|---:|
| 6 | 1 | 17 | 16.6 |
| 7 | 3 | 45 | 13.6 |
| 8 | 6 | 108 | 17.0 |
| 9 | 16 | 243 | 15.2 |
| 10 | 44 | 271 | 6.2 |
| 11 | 142 | 318 | 2.2 |
| **all** | **215** | **1018** | 4.7 |

**Raster overview** (`raster/*.pmtiles`, PNG)
| zoom | tiles/date | KB/date | KB/tile |
|---:|---:|---:|---:|
| 7 | 3 | 54 | 16.3 |
| 8 | 6 | 145 | 24.1 |
| 9 | 16 | 358 | 22.9 |
| 10 | 42 | 833 | 19.7 |
| **all** | **71** | **1419** | 19.9 |

**Raster hi-res** (`raster_hi/*.pmtiles`, WebP)
| zoom | tiles/date | KB/date | KB/tile |
|---:|---:|---:|---:|
| 10 | 42 | 221 | 5.2 |
| 11 | 136 | 507 | 3.7 |
| 12 | 427 | 1156 | 2.7 |
| 13 | 1312 | 2694 | 2.0 |
| **all** | **1918** | **4578** | 2.4 |

> **Note:** PNG tiles are ~20 KB; native WebP tiles are only ~2 KB (8–10× smaller) — lossless WebP
> + the sparse anomaly content compress very well. The vector's z9 tile (~15 KB) is the heaviest
> *per-tile* unit a low-zoom viewer pulls.

---

## 6c. Data transferred — a normal session

A user only downloads the **viewport** tiles (~16 for a laptop screen), not the whole archive — and
at low zoom the whole country is already only a few tiles. Per-date viewport cost by zoom:

| View | Layer | Viewport tiles | **Per date** |
|---|---|---:|---:|
| Country (z6–7) | vector | 1–3 | ~20–45 KB |
| Regional (z9) | vector | ~16 | ~240 KB |
| Regional (z10) | raster | ~16 | ~315 KB |
| Local (z12) | WebP | ~16 | ~45 KB |
| Native (z13) | WebP | ~16 | ~35 KB |

> Counter-intuitively the **heaviest zoom is z9–10** (big vector/PNG tiles, many in view), not z13
> (tiny WebP tiles, small area). High-zoom *play* stutter was therefore **latency** (open a new
> per-date archive + decode), not bandwidth — which is exactly what the look-ahead prefetch fixes.

**Whole-session estimates** (data served by *our* app, excluding the external basemap):

| Session | Zoom | Dates | Data |
|---|---|---:|---:|
| Quick glance (scrub) | z7 | 30 | ~1.2 MB |
| Full country play-through | z7 | 647 | ~27 MB |
| Regional study (scrub) | z9–10 | 100 | ~28 MB |
| Local-detail play (one valley) | z12–13 | 100 | ~4 MB |
| **Typical mixed session** | mixed | ~150 | **~15–20 MB** |
| App shell (once) | — | — | ~1 MB JS/CSS |
| Satellite basemap (cached) | — | — | ~1–2 MB |

> A typical visit moves **~15–25 MB**; a "watch every date over the whole country, then explore a
> few regions" power session is **~50 MB**. Region time-series queries (`/timeseries`) add only a
> few KB of JSON each.

---

## 7. The four rendering approaches (benchmark dimensions)

Measured numbers behind the trade-offs. *Date-switch* = bytes fetched for one new date in a
**~16-tile viewport** (tiles-in-view × the per-tile sizes measured in §6b), at a regional (z9)
and a local (z13) zoom.

| Dimension | On-the-fly COG | Vector PMTiles | Raster PMTiles | **Hybrid** |
|---|---|---|---|---|
| Baked storage | 0 (¹ 163 GB COG src) | 559 MB | 2.5 GB | 3.1 GB |
| Storage / date | — | 0.86 MB | 3.9 MB | 4.8 MB |
| Build time (1×CPU) | — | ~2.5 h | ~6 h | ~9 h |
| Date-switch @z9 ² | server re-render | 243 KB | 358 KB | 243 KB |
| Date-switch @z13 ² | server re-render | ~15 KB (z9 overzoom, blocky) | 32 KB | 32 KB |
| Tiles / switch @z13 | 1 render | 1 (overzoom) | 16 WebP | 16 WebP |
| Max resolution | native 10 m (z18) | ~z9 (160 m) | native 10 m (z13) | native 10 m (z13) |
| Needs a server to render | **yes** | no | no | no |
| Scrub smoothness | poor | excellent | fair | good (low) → improving (high) |

¹ COG bakes no tiles but renders on demand from the ~163 GB source COGs (CPU per request).
² Bytes = measured KB/tile (§6b) × tiles in view; app shell (~2–3 MB) + external basemap cached
once and excluded. Wall-clock latency (p50/p95 ms) still needs the Playwright harness (§9) — the
figures above are exact byte/tile counts.

```mermaid
flowchart LR
    subgraph Hybrid zoom handoff
        direction LR
        A["z3–9<br/>vector polygons<br/>(smooth, 559 MB)"] -->|"z ≥ 10"| B["z10–13<br/>native WebP raster<br/>(~10 m, 1.82 GB)"]
    end
```

---

## 8. Effort estimate

### 8a. Development (what it took to build)

| Component | Person-days |
|---|---:|
| Data audit & understanding (zarr chunking, sparsity, sign separation) | 1.0 |
| Raster pipeline (sign-separated MAX-pyramid, GDAL `max`-resampling gotchas) | 2.5 |
| Native WebP hi-res raster (z10–13) | 1.0 |
| Vector pipeline (per-date tilesets, tippecanoe, low-zoom smoothness debugging) | 2.5 |
| Hybrid frontend (double-buffer, look-ahead prefetch, HUD, basemap, zoom handoff) | 3.0 |
| Region dynamics (200 m parquet design, Morton sort, DuckDB endpoint, Traces UI) | 2.5 |
| Deployment (HF Docker Space, `/data` bucket, 1 GB storage-limit wrangling) | 1.5 |
| Integration, polish, attribution, docs | 1.0 |
| **Total** | **≈ 15** |

### 8b. Benchmark-ization (to make it a measured, reproducible benchmark)

| Task | Person-days |
|---|---:|
| Define metrics + harness (cold-load, date-switch latency, FPS, memory, bytes-on-wire) | 2.0 |
| Automated measurement (scripted Playwright / Lighthouse runs per approach) | 2.0 |
| One-command reproducible build (Makefile / DVC, pinned deps, seeds) | 1.5 |
| Result aggregation → plots → auto-generated report | 1.0 |
| Documentation & write-up | 1.0 |
| **Total** | **≈ 7.5** |

> **Grand total: ≈ 22.5 person-days (~4–5 weeks for one engineer)** to go from raw zarr to a
> polished, measured, reproducible rendering benchmark.

---

## 9. Making it a benchmark — what to measure

A fair benchmark of "interactive country-wide time-series rendering" should report, per approach:

1. **Cold load** — time to first interactive frame (ms), bytes transferred.
2. **Date-switch latency** — p50 / p95 ms to fully render the next date, at z6 and at z13.
3. **Scrub smoothness** — sustained frames/sec while playing at 2× / 4×.
4. **Storage** — total baked bytes; bytes/date.
5. **Build cost** — wall-clock CPU-hours; reproducibility.
6. **Resolution ceiling** — finest native zoom served.
7. **Server dependency** — render-on-request vs fully static.
8. **Region analytics** — `/timeseries` latency vs cell resolution.

Harness: a headless browser (Playwright) drives each `/exp/*` page, scripts play-throughs,
and captures `performance` + network traces; results feed the plots in this report.

---

## 10. Reproduce

```bash
# 0. data lives in /data (bucket): ndvi_dataset_spatial.zarr + forest_mask.npy
# 1. build artifacts (≈ 9 h total)
python build_raster_pmtiles.py     # PNG overview z3–10
python build_raster_hi.py          # native WebP z10–13   (the 4.7 h step)
bash   build_vector_perdate.sh     # vector polygons z3–9
CELL_PX=20 python build_cells.py   # 200 m region parquet

# 2. serve
uvicorn app:app --host 0.0.0.0 --port 7860

# 3. deploy (targeted, avoids re-staging 4 GB of tiles)
python deploy_files.py
```

*Generated for the Forest-Browning Monitor — see `benchmark.html` for the interactive version
with charts and diagrams.*
