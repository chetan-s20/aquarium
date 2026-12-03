<#
Start FISHUT live: API, camera stream, ESP32 board and dashboard, each in its own window.

    .\run.ps1                          # ESP32 on COM5, USB camera 1, tank-1
    .\run.ps1 -Port COM3 -Camera 0     # other hardware
    .\run.ps1 -Fish -MaxFish 6         # also fish activity and the fish tracker (once fish are in)

Close a window to stop that part; parts already running are skipped. Needs the Python and Node
packages installed once (README, "Run it locally"). If scripts are blocked on a PC:
    powershell -ExecutionPolicy Bypass -File run.ps1
#>
param(
    [string]$Port = "COM5",  # ESP32 board (Device Manager, "Ports")
    [int]$Camera = 1,        # USB tank camera; 0 is usually the laptop's own camera
    [string]$Tank = "tank-1",
    [int]$Every = 5,         # seconds per stored board reading: 5 while calibrating, 60 after
    [switch]$Fish,           # also fish activity + tracker; on an empty tank they record only noise
    [int]$MaxFish = 6
)
$ErrorActionPreference = "Stop"
$root = $PSScriptRoot

function Test-Listening([int]$p) {
    [bool](Get-NetTCPConnection -State Listen -LocalPort $p -ErrorAction SilentlyContinue)
}

function Test-Running([string]$script) {
    [bool](Get-CimInstance Win32_Process -Filter "Name='python.exe'" | Where-Object { $_.CommandLine -like "*$script*" })
}

function Start-Part([string]$title, [string]$dir, [string]$command, [int]$port = 0) {
    $script = ($command -split " ")[1]  # e.g. scripts/serial_bridge.py
    if (($port -and (Test-Listening $port)) -or (-not $port -and (Test-Running $script))) {
        Write-Host "  $title is already running"
        return
    }
    $inner = "`$Host.UI.RawUI.WindowTitle = 'FISHUT $title'; Set-Location -LiteralPath '$dir'; $command"
    Start-Process powershell -ArgumentList "-NoExit", "-NoProfile", "-Command", $inner | Out-Null
    Write-Host "  started $title"
}

Write-Host "Database: migrations and the tank registration (safe to repeat)"
Push-Location "$root\backend"
python -m alembic upgrade head
if ($LASTEXITCODE) { Pop-Location; throw "database migration failed: are the backend packages installed? (README)" }
python scripts/seed.py
if ($LASTEXITCODE) { Pop-Location; throw "registering the tank failed" }
Pop-Location

Write-Host "Starting:"
Start-Part "API" "$root\backend" "python -m uvicorn app.main:app --host 127.0.0.1 --port 8000" 8000
Start-Part "camera" $root "python ml/camera_stream.py --source $Camera --tank $Tank" 8081
Start-Part "ESP32 board" "$root\backend" "python scripts/serial_bridge.py --port $Port --tank $Tank --every $Every"
Start-Part "dashboard" "$root\frontend" "npm run dev" 5173
if ($Fish) {
    $stream = "http://127.0.0.1:8081/$Tank.mjpg"
    Start-Part "fish activity" $root "python ml/fish_activity.py --source $stream --tank $Tank --api http://127.0.0.1:8000"
    Start-Part "fish tracker" $root "python ml/track_fish.py --source $stream --tank $Tank --max-fish $MaxFish --api http://127.0.0.1:8000"
}

for ($i = 0; $i -lt 30 -and -not (Test-Listening 5173); $i++) { Start-Sleep -Seconds 1 }
Start-Process "http://localhost:5173/#/sensors"
Write-Host "Dashboard: http://localhost:5173  (Sensors page opened)"
