"""Aggregate the per-pixel anomaly scores to a fine grid → cells.parquet.

For the lasso/time-series workbench: per (cell, growing-season date) we store the
sum of valid scores, the valid pixel count, the anomaly count, and the sign-separated
sums/counts. A drawn region selects cells (DuckDB + Parquet) and aggregates them per
date into a time series — every metric is EXACT (sums, not samples), so:
  regional mean score = sum(sum_score) / sum(valid_count)
  total browning      = sum(sum_neg)   ;  total greening = sum(sum_pos)
  anomaly fraction    = sum(anom_count) / sum(valid_count)

Only non-empty (cell, date) pairs are written, so the file is natively sparse — the
~68 billion mostly-empty pixel-dates of the raw zarr never appear. Cells default to
200 m (CELL_PX=20 px @ 10 m); the rows are Morton (Z-order) sorted so DuckDB can
prune row-groups by the bbox of a drawn region and keep queries fast.

Usage:  PYTHONIOENCODING=utf-8 FOREST_BROWNING_DATA_DIR=data CELL_PX=20 python build_cells.py
"""
import os

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
import zarr
from rasterio.crs import CRS
from rasterio.warp import transform

REF_LEFT, REF_BOTTOM, REF_RIGHT, REF_TOP = 2474090.0, 1065110.0, 2851370.0, 1310530.0
REF_WIDTH = 37728
SCORE_THRESHOLD = -1.5
CELL = int(os.environ.get("CELL_PX", "20"))     # 20 px @ 10 m = 200 m cells
SEASON = {5, 6, 7, 8, 9, 10}
DATA = os.environ.get("FOREST_BROWNING_DATA_DIR", "data")

print("Loading forest mask...", flush=True)
mask = np.load(f"{DATA}/forest_mask.npy")
flat = np.flatnonzero(mask == 1)
del mask
rows = (flat // REF_WIDTH).astype(np.int32)
cols = (flat % REF_WIDTH).astype(np.int32)
del flat
ROW0, COL0 = int(rows.min()), int(cols.min())
ROW1, COL1 = int(rows.max()), int(cols.max())
CROP_W = COL1 - COL0 + 1
FR = rows - ROW0
FC = cols - COL0
del rows, cols
res = (REF_RIGHT - REF_LEFT) / REF_WIDTH
CROP_LEFT = REF_LEFT + COL0 * res
CROP_TOP = REF_TOP - ROW0 * res

# cell id per forest pixel → compact index
ncols = CROP_W // CELL + 1
cid = (FR // CELL) * ncols + (FC // CELL)
del FR, FC
uniq = np.unique(cid)
remap = np.full(int(cid.max()) + 1, -1, dtype=np.int64)
remap[uniq] = np.arange(uniq.size)
cidx = remap[cid].astype(np.int32)
del cid, remap
NC = uniq.size

# cell-centre lon/lat
ur, uc = uniq // ncols, uniq % ncols
cx = CROP_LEFT + (uc * CELL + CELL / 2) * res
cy = CROP_TOP - (ur * CELL + CELL / 2) * res
lon, lat = transform(CRS.from_epsg(2056), CRS.from_epsg(4326), cx.tolist(), cy.tolist())
lon = np.asarray(lon, dtype=np.float32)
lat = np.asarray(lat, dtype=np.float32)
print(f"{NC:,} forest cells ({CELL*10} m)", flush=True)

g = zarr.open_group(f"{DATA}/ndvi_dataset_spatial.zarr", mode="r")
S = g["anomaly_scores"]
dates = np.array([d if isinstance(d, str) else d.decode("utf-8") for d in g["dates"][:]])
order = np.argsort(dates, kind="stable")
sd = dates[order]
keep = np.array([int(s[5:7]) in SEASON for s in sd])
sel_rows = order[keep]
sel_dates = sd[keep]
print(f"{len(sel_dates)} growing-season dates", flush=True)

p_lon, p_lat, p_date, p_sum, p_valid, p_anom = [], [], [], [], [], []
p_spos, p_cpos, p_sneg, p_cneg = [], [], [], []   # sign-separated for the trace combos
p_cell, p_didx = [], []                           # compact cell id + date index, for the Z-order sort
for i in range(len(sel_rows)):
    col = S[int(sel_rows[i]), :].astype(np.float32)
    valid = ~np.isnan(col)
    vi = cidx[valid]
    cv = col[valid]
    sum_score = np.bincount(vi, weights=cv, minlength=NC)
    valid_cnt = np.bincount(vi, minlength=NC).astype(np.int32)
    anom_cnt = np.bincount(cidx[valid & (col <= SCORE_THRESHOLD)], minlength=NC).astype(np.int32)
    # greening (+) and browning (−) sums/counts per cell, for "treat only positive /
    # only negative" totals and averages in the comparison traces.
    pos, neg = cv > 0, cv < 0
    sum_pos = np.bincount(vi, weights=np.where(pos, cv, 0.0), minlength=NC)
    sum_neg = np.bincount(vi, weights=np.where(neg, cv, 0.0), minlength=NC)
    cnt_pos = np.bincount(vi[pos], minlength=NC).astype(np.int32)
    cnt_neg = np.bincount(vi[neg], minlength=NC).astype(np.int32)
    nz = np.flatnonzero(valid_cnt > 0)
    if nz.size == 0:
        continue
    p_lon.append(lon[nz]); p_lat.append(lat[nz])
    p_date.append(np.full(nz.size, sel_dates[i]))
    p_sum.append(sum_score[nz].astype(np.float32))
    p_valid.append(valid_cnt[nz]); p_anom.append(anom_cnt[nz])
    p_spos.append(sum_pos[nz].astype(np.float32)); p_cpos.append(cnt_pos[nz])
    p_sneg.append(sum_neg[nz].astype(np.float32)); p_cneg.append(cnt_neg[nz])
    p_cell.append(nz.astype(np.int32)); p_didx.append(np.full(nz.size, i, dtype=np.int16))
    if i % 50 == 0:
        print(f"  {i}/{len(sel_rows)} {sel_dates[i]}", flush=True)

# --- concatenate, then Morton (Z-order) sort so spatially-near rows are adjacent ---
lon_a = np.concatenate(p_lon);   lat_a = np.concatenate(p_lat)
sum_a = np.concatenate(p_sum);   val_a = np.concatenate(p_valid); ano_a = np.concatenate(p_anom)
spos_a = np.concatenate(p_spos); cpos_a = np.concatenate(p_cpos)
sneg_a = np.concatenate(p_sneg); cneg_a = np.concatenate(p_cneg)
cell_a = np.concatenate(p_cell); didx_a = np.concatenate(p_didx)
del p_lon, p_lat, p_sum, p_valid, p_anom, p_spos, p_cpos, p_sneg, p_cneg, p_cell, p_didx, p_date
print(f"{cell_a.size:,} (cell,date) rows; sorting by Z-order...", flush=True)

def _part1by1(n):                       # spread 16 low bits of n with zero gaps
    n = n.astype(np.uint32) & 0x0000FFFF
    n = (n | (n << 8)) & 0x00FF00FF
    n = (n | (n << 4)) & 0x0F0F0F0F
    n = (n | (n << 2)) & 0x33333333
    n = (n | (n << 1)) & 0x55555555
    return n
morton_cell = (_part1by1(uc) | (_part1by1(ur) << 1)).astype(np.uint32)   # one code per compact cell
row_morton = morton_cell[cell_a]
order = np.lexsort((didx_a, row_morton))     # primary: Z-order; secondary: date
del row_morton

dates_arr = pa.array(sel_dates)              # 647 unique date strings → dictionary-encoded column
table = pa.table({
    "lon": pa.array(lon_a[order]),
    "lat": pa.array(lat_a[order]),
    "date": pa.DictionaryArray.from_arrays(pa.array(didx_a[order].astype(np.int32)), dates_arr),
    "sum_score": pa.array(sum_a[order]),
    "valid_count": pa.array(val_a[order]),
    "anom_count": pa.array(ano_a[order]),
    "sum_pos": pa.array(spos_a[order]),
    "cnt_pos": pa.array(cpos_a[order]),
    "sum_neg": pa.array(sneg_a[order]),
    "cnt_neg": pa.array(cneg_a[order]),
})
# Smaller row-groups → finer bbox pruning (each group covers a tight lon/lat range).
pq.write_table(table, "cells.parquet", compression="zstd", row_group_size=262_144)
print(f"done: cells.parquet — {table.num_rows:,} rows, {CELL*10} m cells, "
      f"{os.path.getsize('cells.parquet')/1e6:.1f} MB", flush=True)
