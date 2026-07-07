#!/bin/bash
# Runs INSIDE the klokantech/tippecanoe container: tile every per-date NDJSON to its
# own mbtiles. Input polygons are EPSG:3857 (--projection), so no reprojection.
for f in /work/vec_ndjson/*.ndjson; do
  d=$(basename "$f" .ndjson)
  tippecanoe -o "/work/vec_ndjson/$d.mbtiles" -l anomalies \
    --projection=EPSG:3857 -Z3 -z11 --drop-densest-as-needed --force --quiet "$f" \
    || echo "TIPPECANOE FAIL $d"
done
echo "tippecanoe loop done"
