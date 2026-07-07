#!/usr/bin/env bash
# Container entrypoint: pull the data bucket into /data, then start the server.
set -euo pipefail

python sync_bucket.py
exec uvicorn app:app --host 0.0.0.0 --port 7860
