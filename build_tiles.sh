#!/usr/bin/env bash
# Build the anomalies vector PMTiles archive:
#   vectorize.py (polygonize per date) -> tippecanoe (Docker) -> pmtiles.convert
#
# Requires: python (rasterio, zarr, numpy) and Docker (for tippecanoe).
# Reads the source data from $FOREST_BROWNING_DATA_DIR (default ./data).
#
# Usage:
#   ./build_tiles.sh                 # all dates -> anomalies.pmtiles
#   ./build_tiles.sh out.pmtiles 150 151 152   # just these date indices
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"; cd "$ROOT"

OUT="${1:-anomalies.pmtiles}"; shift || true
DATES=("$@")
MAXZOOM="${MAXZOOM:-11}"
NDJSON="${OUT%.pmtiles}.ndjson"
MBTILES="${OUT%.pmtiles}.mbtiles"

echo "[1/3] vectorize -> $NDJSON"
python vectorize.py "$NDJSON" "${DATES[@]}"

echo "[2/3] tippecanoe -> $MBTILES"
WINPWD="$(pwd -W 2>/dev/null || pwd)"
# Per-feature tippecanoe min/maxzoom (set in vectorize.py) place the right-resolution
# colour polygons at each zoom, so low/mid zooms are sparse and safe; only the densest
# z11 tiles can overflow, where --drop-densest-as-needed thins (never at low zoom).
MSYS_NO_PATHCONV=1 docker run --rm -v "${WINPWD}:/work" klokantech/tippecanoe \
  tippecanoe -o "/work/$MBTILES" -l anomalies -n "Forest browning anomalies" \
  -Z3 -z"$MAXZOOM" --drop-densest-as-needed --force "/work/$NDJSON"

echo "[3/3] convert -> $OUT"
python -c "from pmtiles.convert import mbtiles_to_pmtiles as f; f('$MBTILES','$OUT',$MAXZOOM)"
python -c "import os; print('done:', '$OUT', round(os.path.getsize('$OUT')/1e6,2),'MB')"

cat <<EOF

Next: upload to the bucket so the Space serves the full archive from /data:
  hf upload \$HF_BUCKET $OUT anomalies.pmtiles --repo-type dataset
EOF
