<#
Start FISHUT live: API, camera stream, ESP32 board and dashboard, each in its own window.
Installs what is missing first: Python and Node (asks before using winget), PyTorch (the GPU build
when there is an NVIDIA card), the Python packages and the dashboard packages.

    .\run.ps1                          # finds the ESP32 board itself; USB camera 1; tank-1
    .\run.ps1 -Port COM3 -Camera 0     # other hardware
    .\run.ps1 -Fish -MaxFish 4         # also fish activity and the fish tracker (once fish are in)

Close a window to stop that part; parts already running are skipped. If scripts are blocked on a PC:
    powershell -ExecutionPolicy Bypass -File run.ps1
#>
param(
    [string]$Port = "auto",  # ESP32 board; auto = the one USB-serial board plugged in
    [int]$Camera = 1,        # USB tank camera; 0 is usually the laptop's own camera
    [string]$Tank = "tank-1",
    [int]$Every = 5,         # seconds per stored board reading: 5 while calibrating, 60 after
    [switch]$Fish,           # also fish activity + tracker; on an empty tank they record only noise
    [int]$MaxFish = 4,
    [ValidatePattern('^[0-9.]+(,[0-9.]+){3}$')]
    [string]$Water = "0.02,0.04,0.90,0.84",
    [switch]$Upright,
    [switch]$Overhead,
    [switch]$DashboardOnly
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

function Invoke-Quiet([scriptblock]$command) {
    # Windows PowerShell turns warnings a program prints (redirected stderr) into errors that would
    # stop this script; here they are only discarded. Callers check $LASTEXITCODE or the output.
    $ErrorActionPreference = "Continue"
    try { & $command 2>$null } catch { $null }
}

function Test-Python {
    # "python" can be the Microsoft Store stub, which runs nothing: ask the real interpreter its version
    (Invoke-Quiet { python -c "import sys; print(sys.version_info >= (3, 11))" }) -eq "True"
}

function Test-Node {
    $v = Invoke-Quiet { node --version }
    $v -match '^v(\d+)' -and [int]$Matches[1] -ge 20
}

function Install-Tool([string]$what, [string]$wingetId, [scriptblock]$test) {
    if (& $test) { return }
    Write-Host "$what is not installed."
    if ((Get-Command winget -ErrorAction SilentlyContinue) -and ((Read-Host "Install it now with winget? [Y/n]") -notmatch '^n')) {
        winget install --id $wingetId -e
        $env:Path = [Environment]::GetEnvironmentVariable("Path", "Machine") + ";" + [Environment]::GetEnvironmentVariable("Path", "User")
    }
    if (-not (& $test)) { throw "$what is needed: install it (https://www.python.org, https://nodejs.org), then run this again" }
}

function Find-Board {
    # USB-serial chips on ESP32 boards: CH340/CH9102 (1A86), CP210x (10C4), FTDI (0403), ESP32-S2/S3 USB (303A)
    $chips = "VID_1A86", "VID_10C4", "VID_0403", "VID_303A"
    @(Get-PnpDevice -Class Ports -PresentOnly -ErrorAction SilentlyContinue | Where-Object {
            $id = $_.InstanceId; [bool]($chips | Where-Object { $id -like "*$_*" })
        } | ForEach-Object { if ($_.FriendlyName -match '\((COM\d+)\)') { $Matches[1] } })
}

Write-Host "Checking requirements"
Install-Tool "Python 3.11+" "Python.Python.3.11" { Test-Python }
Install-Tool "Node.js 20+" "OpenJS.NodeJS.LTS" { Test-Node }

# Packages: only on the first run, or when a requirements file changes (the stamp is gitignored)
$lists = "$root\backend\requirements.txt", "$root\ml\requirements.txt", "$root\frontend\package-lock.json"
# ...and per Python: a venv and the system Python each need their own packages
$want = (($lists | ForEach-Object { (Get-FileHash $_).Hash }) -join ",") + "|" + (Invoke-Quiet { python -c "import sys; print(sys.executable)" })
$stamp = "$root\.deps-stamp"
$have = if (Test-Path $stamp) { (Get-Content $stamp -Raw).Trim() } else { "" }
if ($want -ne $have -or -not (Test-Path "$root\frontend\node_modules")) {
    Write-Host "Installing packages (first run, or the requirements changed)"
    Invoke-Quiet { python -c "import torch" } | Out-Null
    if ($LASTEXITCODE) {
        # pip's default PyTorch is CPU-only: take a CUDA build when there is an NVIDIA card. Not every
        # CUDA index has every Python (cu121 has no 3.13), so take the first that has this one;
        # cu128 also covers RTX 50-series cards.
        $indexes = if (Get-Command nvidia-smi -ErrorAction SilentlyContinue) { "cu128", "cu126", "cpu" } else { "cpu" }
        foreach ($index in $indexes) {
            python -m pip install torch torchvision --index-url "https://download.pytorch.org/whl/$index"
            if (-not $LASTEXITCODE) { break }
            Write-Warning "no PyTorch build for this Python on $index; trying the next"
        }
        if ($LASTEXITCODE) { throw "installing PyTorch failed" }
        if ($index -ne "cpu" -and (Invoke-Quiet { python -c "import torch; print(torch.cuda.is_available())" }) -ne "True") {
            Write-Warning "PyTorch is installed but cannot use the GPU: update the NVIDIA driver (models then run on the CPU, slower)"
        }
    }
    python -m pip install -r "$root\backend\requirements.txt" -r "$root\ml\requirements.txt"
    if ($LASTEXITCODE) { throw "installing the Python packages failed (close FISHUT windows that use them and run again)" }
    Push-Location "$root\frontend"
    npm install --no-audit --no-fund
    $npmFailed = $LASTEXITCODE
    Pop-Location
    if ($npmFailed) { throw "installing the dashboard packages failed" }
    Set-Content -Path $stamp -Value $want
}

if ($DashboardOnly) { $Port = "" }
if ($Port -eq "auto") {
    $boards = @(Find-Board)  # @(): one board would otherwise come back as a string, and [0] gives "C" of "COM5"
    if ($boards.Count -eq 1) { $Port = $boards[0]; Write-Host "ESP32 board found on $Port" }
    elseif ($boards.Count -eq 0) { Write-Warning "No ESP32 board found: plug it in, or pass -Port COMx. Starting without it."; $Port = "" }
    else { throw "Several USB-serial boards found ($($boards -join ', ')): pass the ESP32's with -Port COMx" }
}

Write-Host "Database: migrations and the tank registration (safe to repeat)"
Push-Location "$root\backend"
python -m alembic upgrade head
if ($LASTEXITCODE) { Pop-Location; throw "database migration failed" }
python scripts/seed.py
if ($LASTEXITCODE) { Pop-Location; throw "registering the tank failed" }
Pop-Location

Write-Host "Starting:"
Start-Part "API" "$root\backend" "python -m uvicorn app.main:app --host 127.0.0.1 --port 8000" 8000
if (-not $DashboardOnly) { Start-Part "camera" $root "python ml/camera_stream.py --source $Camera --tank $Tank" 8081 }
if ($Port) { Start-Part "ESP32 board" "$root\backend" "python scripts/serial_bridge.py --port $Port --tank $Tank --every $Every" }
Start-Part "dashboard" "$root\frontend" "npm run dev" 5173
if ($Fish -and -not $DashboardOnly) {
    $stream = "http://127.0.0.1:8081/$Tank.mjpg"
    $calibrated = Test-Path "$root/ml/models/top_background.npz"
    $upload = "--api http://127.0.0.1:8000"
    $mode = if ($Overhead -or $calibrated) {
        if (-not $calibrated) { $upload = ""; Write-Host "Overhead preview only until calibrated" }
        "--overhead"
    } else {
        Start-Part "fish activity" $root "python ml/fish_activity.py --source $stream --tank $Tank --api http://127.0.0.1:8000"
        $orientation = if ($Upright) { "" } else { "--upside-down" }
        "--aquarium --water $Water $orientation"
    }
    Start-Part "fish tracker" $root "python ml/track_fish.py --source $stream --tank $Tank --max-fish $MaxFish $mode --preview-port 8082 $upload"
}

for ($i = 0; $i -lt 30 -and -not (Test-Listening 5173); $i++) { Start-Sleep -Seconds 1 }
Start-Process "http://localhost:5173/#/sensors"
Write-Host "Dashboard: http://localhost:5173  (Sensors page opened)"
