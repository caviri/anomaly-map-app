#!/usr/bin/env pwsh
# Upload local data files to the Hugging Face dataset bucket (WRITE side).
#
# Reads HF_BUCKET from .env and uploads a folder (default ./data) into the bucket
# root. The Space then pulls these into /data at startup (see sync_bucket.py).
#
# Auth: the Space-scoped token in .env usually CANNOT write a dataset, so log in
# first with a token that owns the bucket:  hf auth login
#
# Usage:  ./push_data.ps1 [local_folder]
param([string]$Src = "data")

$ErrorActionPreference = "Stop"
$root = $PSScriptRoot
Set-Location $root

$envPath = Join-Path $root ".env"
if (-not (Test-Path $envPath)) { throw ".env not found at $envPath" }
$cfg = @{}
foreach ($line in Get-Content $envPath) {
    if ($line -match '^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)$') {
        $cfg[$matches[1]] = $matches[2].Trim().Trim('"')
    }
}
$bucket = $cfg['HF_BUCKET']
if (-not $bucket) { throw "HF_BUCKET must be set in .env" }
if (-not (Test-Path $Src)) { throw "source folder '$Src' not found" }

# Uploads the CONTENTS of $Src to the bucket root.
hf upload $bucket $Src . --repo-type dataset --commit-message "Upload data"
if ($LASTEXITCODE -ne 0) { throw "hf upload failed" }
Write-Host "Uploaded '$Src' -> dataset $bucket"
