$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

$venvUvicorn = Join-Path $PSScriptRoot ".venv\Scripts\uvicorn.exe"
if (-not (Test-Path $venvUvicorn)) {
    Write-Host "Virtual environment not found. Creating .venv and installing dependencies..." -ForegroundColor Cyan
    $py = "C:\Users\WryaIT\AppData\Local\Python\pythoncore-3.15-64\python.exe"
    if (-not (Test-Path $py)) { $py = "python" }
    & $py -m venv .venv
    & (Join-Path $PSScriptRoot ".venv\Scripts\pip.exe") install -r requirements.txt
}

Write-Host "Starting Epson Network Printer Manager at http://localhost:8085 ..." -ForegroundColor Green
& $venvUvicorn app.main:app --host 0.0.0.0 --port 8085
