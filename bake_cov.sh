#!/usr/bin/env bash
# Parallel native-coverage bake of raster_hi (COV_ALPHA on). 8 chunks across the
# 32-thread CPU -> ~1.5 h instead of ~9 h single-process. Builds to raster_hi_cov/
# (current raster_hi/ left intact). Regenerates the index afterwards.
set -u
cd "$(dirname "$0")"
mkdir -p raster_hi_cov
echo "START $(date)"
for i in 0 1 2 3 4 5 6 7; do
  d0=$((i*81)); d1=$((d0+80)); [ "$d1" -gt 646 ] && d1=646
  if [ "$d0" -le 646 ]; then
    COV_ALPHA=55 RASTER_BASE_ZOOM=13 RASTER_HI_OUTDIR=raster_hi_cov WEBP_LOSSLESS=1 \
      FOREST_BROWNING_DATA_DIR=data PYTHONIOENCODING=utf-8 \
      python build_raster_hi.py "$d0" "$d1" > "bake_cov_$i.log" 2>&1 &
  fi
done
wait
echo "ALL CHUNKS DONE $(date)"
COV_ALPHA=0 FOREST_BROWNING_DATA_DIR=data PYTHONIOENCODING=utf-8 python - <<'PY'
import os, json, app
idx = [{"d": d, "date": str(app.DATES[d].date())}
       for d in range(len(app.DATES)) if os.path.exists(f"raster_hi_cov/{d}.pmtiles")]
json.dump(idx, open("raster_hi_cov_index.json", "w"))
tot = sum(os.path.getsize(f"raster_hi_cov/{e['d']}.pmtiles") for e in idx)
print(f"index: {len(idx)} dates, total {tot/1e9:.2f} GB")
PY
echo "BAKE COMPLETE $(date)"
