param()

$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
$upstreamPath = Join-Path $projectRoot 'external\mentis'
$pythonPath = Join-Path $projectRoot '.venv\Scripts\python.exe'
$pin = Get-Content -Raw -Encoding UTF8 -LiteralPath (Join-Path $projectRoot 'reproduction\upstream.json') | ConvertFrom-Json

Push-Location $projectRoot
try {
    if (-not (Test-Path -LiteralPath (Join-Path $upstreamPath 'mentis\engine.py'))) {
        New-Item -ItemType Directory -Force -Path (Join-Path $projectRoot 'external') | Out-Null
        # Per-command OpenSSL backend avoids the restricted Windows credential store.
        & git -c http.sslBackend=openssl clone $pin.repository $upstreamPath
        if ($LASTEXITCODE -ne 0) { throw 'Upstream clone failed.' }
        & git -C $upstreamPath checkout --detach $pin.commit
        if ($LASTEXITCODE -ne 0) { throw 'Could not select the pinned upstream commit.' }
    }
    $currentCommit = (& git -C $upstreamPath rev-parse HEAD).Trim()
    if ($LASTEXITCODE -ne 0 -or $currentCommit -ne $pin.commit) {
        throw "Upstream must be at pinned commit $($pin.commit). Review the checkout before changing it."
    }
    if (-not (Test-Path -LiteralPath $pythonPath)) {
        & python -m venv .venv
        if ($LASTEXITCODE -ne 0) { throw 'Virtual environment creation failed.' }
    }
    # Avoid pip's default cache outside the workspace. Certificate verification stays enabled.
    & $pythonPath -m pip install --no-cache-dir --disable-pip-version-check --no-input --progress-bar off -r requirements-lock.txt
    if ($LASTEXITCODE -ne 0) { throw 'Dependency installation failed.' }
    if (-not (Test-Path -LiteralPath (Join-Path $projectRoot '.env'))) {
        Copy-Item -LiteralPath (Join-Path $projectRoot '.env.example') -Destination (Join-Path $projectRoot '.env')
    }
    & $pythonPath scripts\prepare_texture_smoke.py
    if ($LASTEXITCODE -ne 0) { throw 'Texture fixture preparation failed.' }
    & $pythonPath scripts\reproduce.py check
    if ($LASTEXITCODE -ne 0) { throw 'Offline preflight failed.' }
    Write-Host 'Offline setup complete. No model API requests were made.'
} finally {
    Pop-Location
}
