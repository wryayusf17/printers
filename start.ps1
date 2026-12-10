$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

$venvUvicorn = Join-Path $PSScriptRoot ".venv\Scripts\uvicorn.exe"
if (-not (Test-Path $venvUvicorn)) {
    Write-Host "Virtual environment not found. Creating .venv and installing dependencies..." -ForegroundColor Cyan
    $localPy = Join-Path $env:LOCALAPPDATA "Python\bin\python.exe"
    $py = if (Test-Path $localPy) { $localPy } else { "python" }
    & $py -m venv .venv
    & (Join-Path $PSScriptRoot ".venv\Scripts\pip.exe") install -r requirements.txt
}

Write-Host "Starting Network Printer Fleet Manager at http://localhost:8085 ..." -ForegroundColor Green
& $venvUvicorn app.main:app --host 0.0.0.0 --port 8085
