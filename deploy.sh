#!/usr/bin/env bash
# Deploy the forest-browning app to its Hugging Face Docker Space using the `hf` CLI.
#
# Reads HF_SPACE / HF_TOKEN from .env, ensures the Docker Space exists, builds the
# Space README (hf-space-header.yml front-matter + README.md body) and uploads the
# application code. Data is NOT uploaded — it lives in the persistent-storage
# bucket that Hugging Face mounts at /data.
#
# Requires the Hugging Face CLI:  pip install -U "huggingface_hub[cli]"   (provides `hf`)
# Usage:  ./deploy.sh
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"

# --- Load .env ---
[ -f .env ] || { echo ".env not found at $ROOT/.env" >&2; exit 1; }
set -a
# shellcheck disable=SC1091
. ./.env
set +a
: "${HF_SPACE:?HF_SPACE must be set in .env}"
: "${HF_TOKEN:?HF_TOKEN must be set in .env}"

# --- 1. Ensure the Docker Space exists (protected: viewers must be authenticated) ---
#    --protected is ignored if the Space already exists, so this preserves the
#    current setting and only applies on first creation.
hf repos create "$HF_SPACE" --type space --space-sdk docker --protected --exist-ok --token "$HF_TOKEN"

# --- 2. Build the Space README: front-matter header + project README body ---
README=".hf_README.md"
STAGE=".deploy_stage"
trap 'rm -f "$README"; rm -rf "$STAGE"' EXIT
{ cat hf-space-header.yml; echo; cat README.md; } > "$README"

# --- 3. Upload the README (with the front-matter) ---
hf upload "$HF_SPACE" "$README" README.md --type space --token "$HF_TOKEN" \
    --commit-message "Update Space README"

# --- 4. Upload the application code via a clean staging folder ---
#    Uploading "." with --exclude globs is unreliable on Windows (backslash paths),
#    so stage exactly the files the Space needs and upload that folder in one commit.
rm -rf "$STAGE"; mkdir "$STAGE"
cp app.py pyproject.toml Dockerfile .dockerignore AGENTS.md sync_bucket.py entrypoint.sh anomalies.pmtiles dates.json raster_index.json cells.parquet "$STAGE"/
cp -r static "$STAGE"/static
cp -r raster "$STAGE"/raster
hf upload "$HF_SPACE" "$STAGE" . --type space --token "$HF_TOKEN" --commit-message "Deploy app"
rm -rf "$STAGE"

echo "Deployed: https://huggingface.co/spaces/$HF_SPACE"
