param()

$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
$paths = & python (Join-Path $projectRoot 'project_paths.py') | ConvertFrom-Json
if ($LASTEXITCODE -ne 0 -or $null -eq $paths) { throw 'Cannot read config.yaml.' }
$upstreamPath = Join-Path $projectRoot $paths.mentis
$venvPath = Join-Path $projectRoot $paths.venv
$pythonPath = Join-Path $venvPath 'Scripts\python.exe'
$envFile = Join-Path $projectRoot $paths.env_file
$pin = Get-Content -Raw -Encoding UTF8 -LiteralPath (Join-Path $projectRoot 'reproduction\upstream.json') | ConvertFrom-Json

Push-Location $projectRoot
try {
    if (-not (Test-Path -LiteralPath (Join-Path $upstreamPath 'mentis\engine.py'))) {
        New-Item -ItemType Directory -Force -Path (Split-Path -Parent $upstreamPath) | Out-Null
        # Per-command OpenSSL backend avoids the restricted Windows credential store.
        & git -c http.sslBackend=openssl clone $pin.repository $upstreamPath
        if ($LASTEXITCODE -ne 0) { throw 'Upstream clone failed.' }
        & git -C $upstreamPath checkout --detach $pin.commit
        if ($LASTEXITCODE -ne 0) { throw 'Could not select the pinned upstream commit.' }
    }
    $trustedCheckout = "safe.directory=" + $upstreamPath.Replace('\', '/')
    $currentCommit = (& git -c $trustedCheckout -C $upstreamPath rev-parse HEAD).Trim()
    if ($LASTEXITCODE -ne 0 -or $currentCommit -ne $pin.commit) {
        throw "Upstream must be at pinned commit $($pin.commit). Review the checkout before changing it."
    }
    if (-not (Test-Path -LiteralPath $pythonPath)) {
        & python -m venv $venvPath
        if ($LASTEXITCODE -ne 0) { throw 'Virtual environment creation failed.' }
    }
    # Avoid pip's default cache outside the workspace. Certificate verification stays enabled.
    & $pythonPath -m pip install --no-cache-dir --disable-pip-version-check --no-input --progress-bar off -r $paths.requirements_lock
    if ($LASTEXITCODE -ne 0) { throw 'Dependency installation failed.' }
    if (-not (Test-Path -LiteralPath $envFile)) {
        New-Item -ItemType Directory -Force -Path (Split-Path -Parent $envFile) | Out-Null
        Copy-Item -LiteralPath (Join-Path $projectRoot '.env.example') -Destination $envFile
    }
    & $pythonPath -m reproduction.run check
    if ($LASTEXITCODE -ne 0) { throw 'Offline preflight failed.' }
    Write-Host 'Offline setup complete. No model API requests were made.'
} finally {
    Pop-Location
}
