"""Per-zoom tile counts + bytes for the per-date PMTiles archives, averaged over a
few representative dates. Used for the benchmark's by-zoom summary + session-transfer
estimates."""
import glob
from collections import defaultdict

from pmtiles.reader import MmapSource, all_tiles

SAMPLE = [120, 300, 480]   # mid-season indices


def per_zoom(path):
    cnt, byt = defaultdict(int), defaultdict(int)
    with open(path, "rb") as f:
        for zxy, data in all_tiles(MmapSource(f)):
            z = zxy[0] if isinstance(zxy, (tuple, list)) else zxy
            cnt[z] += 1
            byt[z] += len(data)
    return cnt, byt


for kind, sub in [("vector z3-9", "vector"), ("raster z3-10", "raster"), ("raster_hi z10-13", "raster_hi")]:
    agg_c, agg_b, n = defaultdict(int), defaultdict(int), 0
    for i in SAMPLE:
        p = f"{sub}/{i}.pmtiles"
        if not glob.glob(p):
            continue
        c, b = per_zoom(p)
        for z in c:
            agg_c[z] += c[z]; agg_b[z] += b[z]
        n += 1
    if n == 0:
        print(f"\n== {kind}: no files ==")
        continue
    print(f"\n== {kind}  (avg of {n} dates) ==")
    print(f"{'zoom':>4} {'tiles/date':>11} {'KB/date':>10} {'avg KB/tile':>12}")
    tot_c = tot_b = 0
    for z in sorted(agg_c):
        c = agg_c[z] / n; b = agg_b[z] / n / 1024
        print(f"{z:>4} {c:>11.0f} {b:>10.1f} {(b/c if c else 0):>12.2f}")
        tot_c += c; tot_b += b
    print(f"{'ALL':>4} {tot_c:>11.0f} {tot_b:>10.1f} {(tot_b/tot_c if tot_c else 0):>12.2f}")
