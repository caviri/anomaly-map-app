#!/usr/bin/env bash
# Upload local data files to the Hugging Face dataset bucket (WRITE side).
#
# Reads HF_BUCKET from .env and uploads a folder (default ./data) into the bucket
# root. The Space then pulls these into /data at startup (see sync_bucket.py).
#
# Auth: the Space-scoped token in .env usually CANNOT write a dataset, so log in
# first with a token that owns the bucket:  hf auth login
#
# Usage:  ./push_data.sh [local_folder]
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"; cd "$ROOT"

[ -f .env ] || { echo ".env not found at $ROOT/.env" >&2; exit 1; }
# Read ONLY HF_BUCKET. Do not export the Space-scoped HF_TOKEN from .env — it
# usually can't write a dataset (403). Authenticate with `hf auth login` instead.
HF_BUCKET="$(grep -E '^[[:space:]]*HF_BUCKET[[:space:]]*=' .env | head -1 | cut -d= -f2- | tr -d '"' | xargs)"
: "${HF_BUCKET:?HF_BUCKET must be set in .env}"

SRC="${1:-data}"
[ -d "$SRC" ] || { echo "source folder '$SRC' not found" >&2; exit 1; }

# Uploads the CONTENTS of "$SRC" to the bucket root (forest_mask.npy, the zarr
# datasets, the shapefile set, ...).
hf upload "$HF_BUCKET" "$SRC" . --repo-type dataset --commit-message "Upload data"
echo "Uploaded '$SRC' -> dataset $HF_BUCKET"
