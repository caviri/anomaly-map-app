"""Upload-only deploy that does NOT touch repos/create (which has a 20/day limit
that the `hf` CLI trips on every push). The Space already exists, so we just commit
files with the huggingface_hub API. Reads HF_SPACE / HF_TOKEN from .env."""
import shutil
from pathlib import Path

from huggingface_hub import HfApi

ROOT = Path(__file__).parent
cfg = {}
for line in (ROOT / ".env").read_text(encoding="utf-8").splitlines():
    line = line.strip()
    if "=" in line and not line.startswith("#"):
        k, v = line.split("=", 1)
        cfg[k.strip()] = v.strip().strip('"')
space, token = cfg["HF_SPACE"], cfg["HF_TOKEN"]
api = HfApi(token=token)

# README = front-matter header + project README body (UTF-8, no BOM).
header = (ROOT / "hf-space-header.yml").read_text(encoding="utf-8").rstrip()
body = (ROOT / "README.md").read_text(encoding="utf-8")
readme = ROOT / ".hf_README.md"
readme.write_text(header + "\n\n" + body, encoding="utf-8")
try:
    api.upload_file(path_or_fileobj=str(readme), path_in_repo="README.md",
                    repo_id=space, repo_type="space", commit_message="Update README")
finally:
    readme.unlink(missing_ok=True)

# Stage exactly the files the Space needs, then commit the folder in one go.
stage = ROOT / ".deploy_stage"
if stage.exists():
    shutil.rmtree(stage)
stage.mkdir()
for f in ["app.py", "pyproject.toml", "Dockerfile", ".dockerignore", "AGENTS.md",
          "sync_bucket.py", "entrypoint.sh", "dates.json", "raster_index.json",
          "vector_index.json", "raster_hi_index.json", "cells.parquet"]:
    shutil.copy2(ROOT / f, stage / f)
shutil.copytree(ROOT / "static", stage / "static")
shutil.copytree(ROOT / "raster", stage / "raster")
shutil.copytree(ROOT / "vector", stage / "vector")
shutil.copytree(ROOT / "raster_hi", stage / "raster_hi")
try:
    api.upload_folder(folder_path=str(stage), repo_id=space, repo_type="space",
                      commit_message="Deploy multi-resolution colored-polygon vector")
finally:
    shutil.rmtree(stage, ignore_errors=True)
print("Deployed:", f"https://huggingface.co/spaces/{space}")
