#!/usr/bin/env bash
# Build per-date vector PMTiles: build_vector_perdate.py (NDJSON in EPSG:3857, one per
# date) -> tippecanoe per date (one container loop) -> pmtiles per date. Writes
# vector/{d}.pmtiles + vector_index.json + dates.json.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"; cd "$ROOT"
NDDIR="vec_ndjson"

echo "[1/3] per-date NDJSONs (EPSG:3857)"
rm -rf "$NDDIR" vector; mkdir -p vector
RASTER_BASE_ZOOM="${RASTER_BASE_ZOOM:-8}" MAXZOOM="${MAXZOOM:-11}" DIV_K="${DIV_K:-6}" \
  COVERSEN="${COVERSEN:-64}" FOREST_BROWNING_DATA_DIR=data SKIP_BUCKET_SYNC=1 \
  PYTHONIOENCODING=utf-8 python build_vector_perdate.py "$NDDIR"

echo "[2/3] tippecanoe per date (single container)"
WINPWD="$(pwd -W 2>/dev/null || pwd)"
MSYS_NO_PATHCONV=1 docker run --rm -v "${WINPWD}:/work" klokantech/tippecanoe \
  bash /work/vec_tippecanoe.sh

echo "[3/3] convert mbtiles -> vector/{d}.pmtiles"
PYTHONIOENCODING=utf-8 python -c "
import os, glob
from pmtiles.convert import mbtiles_to_pmtiles
mbs = sorted(glob.glob('$NDDIR/*.mbtiles'))
for mb in mbs:
    d = os.path.splitext(os.path.basename(mb))[0]
    mbtiles_to_pmtiles(mb, f'vector/{d}.pmtiles', 11)
print('converted', len(mbs), 'pmtiles')
"
rm -rf "$NDDIR"
python -c "import glob,os; v=glob.glob('vector/*.pmtiles'); print('DONE:', len(v), 'vector pmtiles,', round(sum(os.path.getsize(f) for f in v)/1e6,1),'MB')"
