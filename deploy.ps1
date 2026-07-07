#!/usr/bin/env pwsh
# Deploy the forest-browning app to its Hugging Face Docker Space using the `hf` CLI.
#
# Reads HF_SPACE / HF_TOKEN from .env, ensures the Docker Space exists, builds the
# Space README (hf-space-header.yml front-matter + README.md body) and uploads the
# application code. Data is NOT uploaded — it lives in the persistent-storage
# bucket that Hugging Face mounts at /data.
#
# Requires the Hugging Face CLI:  pip install -U "huggingface_hub[cli]"   (provides `hf`)
# Usage:  ./deploy.ps1

$ErrorActionPreference = "Stop"
$root = $PSScriptRoot

# --- Load .env ---
$envPath = Join-Path $root ".env"
if (-not (Test-Path $envPath)) { throw ".env not found at $envPath" }
$cfg = @{}
foreach ($line in Get-Content $envPath) {
    if ($line -match '^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)$') {
        $cfg[$matches[1]] = $matches[2].Trim().Trim('"')
    }
}
$space = $cfg['HF_SPACE']
$token = $cfg['HF_TOKEN']
if (-not $space -or -not $token) { throw "HF_SPACE and HF_TOKEN must be set in .env" }

# --- 1. Ensure the Docker Space exists (protected: viewers must be authenticated) ---
#    --protected is ignored if the Space already exists, so this preserves the
#    current setting and only applies on first creation. Non-fatal: once the Space
#    exists this is a no-op, and repo-create has its own (20/day) rate limit that
#    must not block plain uploads.
hf repos create $space --type space --space-sdk docker --protected --exist-ok --token $token
if ($LASTEXITCODE -ne 0) { Write-Warning "repos create skipped (Space already exists or create rate-limited); continuing to upload" }

# --- 2. Build the Space README: front-matter header + project README body ---
#    .NET WriteAllText writes UTF-8 *without* a BOM, so the leading `---`
#    front-matter is recognised by Hugging Face.
#    Read as UTF-8 explicitly: Windows PowerShell 5.1's `Get-Content` defaults to
#    cp1252, which mojibakes the UTF-8 emoji (🌲) in the front-matter and makes
#    Hugging Face reject the metadata. ReadAllText auto-detects the BOM / UTF-8.
$readme = Join-Path $root ".hf_README.md"
$header = ([System.IO.File]::ReadAllText((Join-Path $root "hf-space-header.yml"))).TrimEnd()
$body   = [System.IO.File]::ReadAllText((Join-Path $root "README.md"))
[System.IO.File]::WriteAllText($readme, "$header`n`n$body")

try {
    # --- 3. Upload the README (with the front-matter) ---
    hf upload $space $readme "README.md" --type space --token $token --commit-message "Update Space README"
    if ($LASTEXITCODE -ne 0) { throw "hf upload README failed" }
}
finally {
    Remove-Item $readme -Force -ErrorAction SilentlyContinue
}

# --- 4. Upload the application code via a clean staging folder ---
#    Uploading "." with --exclude globs is unreliable on Windows (backslash paths),
#    so stage exactly the files the Space needs and upload that folder in one commit.
$stage = Join-Path $root ".deploy_stage"
if (Test-Path $stage) { Remove-Item $stage -Recurse -Force }
New-Item -ItemType Directory -Path $stage | Out-Null
Copy-Item app.py, pyproject.toml, Dockerfile, .dockerignore, AGENTS.md, sync_bucket.py, entrypoint.sh, anomalies.pmtiles, dates.json, raster_index.json, cells.parquet $stage
Copy-Item static (Join-Path $stage "static") -Recurse
Copy-Item raster (Join-Path $stage "raster") -Recurse
try {
    hf upload $space $stage . --type space --token $token --commit-message "Deploy app"
    if ($LASTEXITCODE -ne 0) { throw "hf upload code failed" }
}
finally {
    Remove-Item $stage -Recurse -Force -ErrorAction SilentlyContinue
}

Write-Host "Deployed: https://huggingface.co/spaces/$space"
