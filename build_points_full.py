"""Full reverse-hybrid points bake: all 647 dates -> points/{d}.pmtiles. Batches of 10
to bound disk (gen NDJSON -> tippecanoe in Docker -> mbtiles -> pmtiles -> delete intermediates).

Usage: POINTS_MINZ=12 POINTS_MAXZ=14 FOREST_BROWNING_DATA_DIR=data \
       PYTHONIOENCODING=utf-8 python build_points_full.py
"""
import json
import os
import subprocess
import time

os.environ.setdefault("FOREST_BROWNING_DATA_DIR", "data")

import app
from pmtiles.convert import mbtiles_to_pmtiles
from build_points_perdate import date_ndjson

OUT, TMP = "points", "pts_tmp"
MINZ = os.environ.get("POINTS_MINZ", "12")
MAXZ = os.environ.get("POINTS_MAXZ", "14")
HOST = os.getcwd().replace("\\", "/")            # Docker volume mount (Windows path, fwd slashes)
BATCH = 10
os.makedirs(OUT, exist_ok=True)
os.makedirs(TMP, exist_ok=True)


def tile_batch():
    cmd = (f'for f in /work/{TMP}/*.ndjson; do d=$(basename "$f" .ndjson); '
           f'tippecanoe -o "/work/{TMP}/$d.mbtiles" -l anomalies --projection=EPSG:3857 '
           f'-Z{MINZ} -z{MAXZ} --drop-densest-as-needed --force --quiet "$f"; done')
    subprocess.run(["docker", "run", "--rm", "-v", f"{HOST}:/work",
                    "klokantech/tippecanoe", "bash", "-c", cmd], check=True)


def main():
    index, t0 = [], time.time()
    ndates = len(app.DATES)
    for start in range(0, ndates, BATCH):
        batch = list(range(start, min(start + BATCH, ndates)))
        made = []
        for d in batch:                                   # 1) generate NDJSON for the batch
            p = os.path.join(TMP, f"{d}.ndjson")
            with open(p, "w", encoding="utf-8") as f:
                n = date_ndjson(d, f)
            if n:
                made.append(d)
            else:
                os.remove(p)
        if made:
            tile_batch()                                  # 2) tippecanoe the batch (one Docker run)
            for d in made:                                # 3) mbtiles -> pmtiles, then delete intermediates
                mb = os.path.join(TMP, f"{d}.mbtiles")
                if os.path.exists(mb):
                    out = os.path.join(OUT, f"{d}.pmtiles")
                    if os.path.exists(out):
                        os.remove(out)
                    mbtiles_to_pmtiles(mb, out, maxzoom=int(MAXZ))
                    index.append({"d": d, "date": str(app.DATES[d].date())})
                    os.remove(mb)
                os.remove(os.path.join(TMP, f"{d}.ndjson"))
        el = time.time() - t0
        tot = sum(os.path.getsize(os.path.join(OUT, f"{e['d']}.pmtiles")) for e in index)
        print(f"  through date {batch[-1]}/{ndates - 1}: {len(index)} pmtiles, {tot/1e9:.2f} GB  [{el:.0f}s]", flush=True)
    json.dump(index, open("points_index.json", "w"))
    print(f"DONE: {len(index)} dates -> {OUT}/  ({tot/1e9:.2f} GB)", flush=True)


if __name__ == "__main__":
    main()
