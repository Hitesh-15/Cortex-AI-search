# Configure local Git to use versioned repository hooks (zero external packages required)
$ErrorActionPreference = "Stop"

git config core.hooksPath .githooks
$configured = git config --get core.hooksPath
Write-Host "Configured git core.hooksPath = $configured" -ForegroundColor Green

python scripts/pre_commit_hygiene.py
if ($LASTEXITCODE -ne 0) {
    Write-Warning "Current staged state triggered pre-commit hygiene check."
    exit $LASTEXITCODE
}
Write-Host "Pre-commit hygiene hook verified and active." -ForegroundColor Green
