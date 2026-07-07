"""Populate the local data dir from the Hugging Face dataset bucket (READ side).

Runs at container start (see entrypoint.sh), BEFORE app.py imports its data.
Syncs the contents of HF_BUCKET (a dataset repo) into FOREST_BROWNING_DATA_DIR
(/data) so the app can read them as plain local files. `snapshot_download` is
incremental — files already present and unchanged are not re-downloaded — so it
is safe to run on every start and it picks up newly-uploaded files.

If the bucket can't be reached (missing, or the Space token lacks access), it
logs a warning and continues with whatever is already in /data — so filling
/data directly (Dev Mode / persistent storage) also works.

The matching WRITE side is `hf upload <HF_BUCKET> <local> --repo-type dataset`
(see push_data.ps1 / push_data.sh).
"""
import os

from huggingface_hub import snapshot_download
from huggingface_hub.errors import HfHubHTTPError

DATA_DIR    = os.environ.get("FOREST_BROWNING_DATA_DIR", "/data")
BUCKET      = os.environ.get("HF_BUCKET")
BUCKET_TYPE = os.environ.get("HF_BUCKET_TYPE", "dataset")
TOKEN       = os.environ.get("HF_TOKEN")


def main() -> None:
    if not BUCKET or os.environ.get("SKIP_BUCKET_SYNC"):
        print(f"[sync] bucket sync disabled; using existing contents of {DATA_DIR}.", flush=True)
        return

    print(f"[sync] syncing bucket '{BUCKET}' ({BUCKET_TYPE}) -> {DATA_DIR} ...", flush=True)
    try:
        snapshot_download(
            repo_id=BUCKET,
            repo_type=BUCKET_TYPE,
            local_dir=DATA_DIR,
            token=TOKEN,
        )
        print("[sync] sync complete.", flush=True)
    except (HfHubHTTPError, OSError) as e:
        print(f"[sync] WARNING: could not sync bucket ({type(e).__name__}): {str(e)[:200]}", flush=True)
        print(f"[sync] continuing with existing contents of {DATA_DIR}.", flush=True)


if __name__ == "__main__":
    main()
