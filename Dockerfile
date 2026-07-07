# Forest-browning anomaly map — Hugging Face Space (Docker SDK)
#
# The application data (forest mask, zarr datasets, Switzerland shapefile) is NOT
# baked into this image. It lives in the Space's persistent-storage "bucket",
# which Hugging Face mounts at /data at runtime. We symlink ./data -> /data so the
# app's relative data paths and FOREST_BROWNING_DATA_DIR both resolve into it.

FROM python:3.12-slim

# uv: fast, reproducible dependency installation.
COPY --from=ghcr.io/astral-sh/uv:latest /uv /uvx /bin/

# System libraries the GDAL-based wheels (rasterio, pyogrio) load at runtime but
# do not bundle into their manylinux wheels. Without libexpat1, `import rasterio`
# fails with "libexpat.so.1: cannot open shared object file".
RUN apt-get update \
    && apt-get install -y --no-install-recommends libexpat1 \
    && rm -rf /var/lib/apt/lists/*

# Run as the same uid (1000) Hugging Face uses for the Space runtime so that the
# persistent-storage volume mounted at /data is owned by us and writable.
RUN useradd --create-home --uid 1000 user

ENV HOME=/home/user \
    PATH=/home/user/.local/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    UV_SYSTEM_PYTHON=1 \
    FOREST_BROWNING_DATA_DIR=/data

WORKDIR /app

# Install dependencies first (better layer caching). Kept in sync with pyproject.toml.
RUN uv pip install --system --no-cache \
        anyio \
        duckdb \
        fastapi \
        "geopandas~=1.1" \
        huggingface_hub \
        "matplotlib~=3.10" \
        "numpy~=1.26" \
        "pandas~=2.2" \
        Pillow \
        "rasterio~=1.4" \
        "uvicorn[standard]" \
        "zarr~=3.0.8"

# Application code. The big data stays in the bucket mounted at /data; a small
# fallback anomalies.pmtiles is baked in so the map works before the full archive
# is uploaded to the bucket.
# Layer order = least- to most-frequently changed, so a code/parquet/frontend edit
# keeps the 4 GB of tile layers cached instead of re-copying them every push.
COPY raster ./raster
COPY vector ./vector
COPY raster_hi ./raster_hi
COPY app.py pyproject.toml README.md sync_bucket.py entrypoint.sh dates.json raster_index.json vector_index.json raster_hi_index.json ./
COPY cells.parquet ./
COPY static ./static

# Symlink ./data -> /data (the mounted bucket). The link is dangling at build
# time and resolves once Hugging Face mounts the persistent storage at runtime.
RUN ln -s /data /app/data && chown -R user:user /app

USER user
EXPOSE 7860

# Fetch the bucket into /data, then launch the server.
CMD ["bash", "entrypoint.sh"]
