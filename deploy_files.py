"""Targeted deploy of the SMALL changed files only (no cells.parquet — too big for
the 1 GB Space-repo limit; it goes in the dataset bucket). Edit `adds`/`maybe_deletes`
per round. The HF Docker build reuses cached layers for everything unchanged.

Usage:  python deploy_files.py
"""
from pathlib import Path

from huggingface_hub import CommitOperationAdd, CommitOperationDelete, HfApi

ROOT = Path(__file__).parent
cfg = {}
for line in (ROOT / ".env").read_text(encoding="utf-8").splitlines():
    line = line.strip()
    if "=" in line and not line.startswith("#"):
        k, v = line.split("=", 1)
        cfg[k.strip()] = v.strip().strip('"')
api = HfApi(token=cfg["HF_TOKEN"])
space = cfg["HF_SPACE"]

adds = [
    "static/exp/maplibre-vector.html",
    "static/exp/pmtiles-raster.html",
    "static/exp/raster-dots.html",
    "static/benchmark.html",
]
maybe_deletes = []

for p in adds:
    if not (ROOT / p).exists():
        raise SystemExit(f"missing: {p}")
ops = [CommitOperationAdd(path_in_repo=p, path_or_fileobj=str(ROOT / p)) for p in adds]
deletes = [p for p in maybe_deletes if api.file_exists(space, p, repo_type="space")]
ops += [CommitOperationDelete(path_in_repo=p) for p in deletes]
print("Adds:", adds, flush=True)
print("Deletes (present in repo):", deletes, flush=True)
api.create_commit(
    repo_id=space, repo_type="space", operations=ops,
    commit_message="Fix high-zoom play freeze (wait for style instead of skipping frames; exception-proof loop) across all 3 map apps; benchmark s5: measured per-approach numbers + growing-season rationale",
)
print("Done:", f"https://huggingface.co/spaces/{space}")
