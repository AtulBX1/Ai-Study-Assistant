$ErrorActionPreference = "Stop"
. "$PSScriptRoot\env_d_cache.ps1"
$root = (Resolve-Path "$PSScriptRoot\..").Path
$backend = Join-Path $root "backend"
$frontend = Join-Path $root "frontend"

Push-Location $backend
try {
    Write-Host "Applying database migrations..."
    uv run alembic upgrade head
    if ($LASTEXITCODE) { throw "Database migration failed." }
    Write-Host "Seeding demo account..."
    uv run python scripts/seed_demo.py
    if ($LASTEXITCODE) { throw "Demo seeding failed." }
    if (-not (Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue)) {
        Start-Process -FilePath "uv" -ArgumentList @("run", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "8000") -WorkingDirectory $backend -WindowStyle Hidden
    }
} finally { Pop-Location }

Push-Location $frontend
try {
    npm run build
    if ($LASTEXITCODE) { throw "Frontend production build failed." }
    if (-not (Get-NetTCPConnection -LocalPort 3000 -State Listen -ErrorAction SilentlyContinue)) {
        Start-Process -FilePath "npm" -ArgumentList @("run", "start") -WorkingDirectory $frontend -WindowStyle Hidden
    }
} finally { Pop-Location }
Write-Host "Demo ready: http://localhost:3000 (sign in as demo-me after registering)."
