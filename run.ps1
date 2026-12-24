<#
Start FISHUT live: API, camera stream, ESP32 board and dashboard, each in its own window.
Installs missing dependencies. PyTorch is only needed when fish tracking is enabled.

    .\run.ps1                          # finds the ESP32 board itself; USB camera 1; tank-1
    .\run.ps1 -Port COM3 -Camera 0     # other hardware
    .\run.ps1 -Fish -MaxFish 4         # also fish activity and the fish tracker (once fish are in)

Close a window to stop that part; parts already running are skipped. If scripts are blocked on a PC:
    powershell -ExecutionPolicy Bypass -File run.ps1
#>
param(
    [ValidatePattern('^(auto|none|COM[0-9]+)?$')]
    [string]$Port = "auto",  # ESP32 board; auto = the one USB-serial board plugged in
    [ValidateRange(0, 2147483647)]
    [int]$Camera = 1,        # USB tank camera; 0 is usually the laptop's own camera
    [ValidatePattern('^[A-Za-z0-9_-]{1,19}$')]
    [string]$Tank = "tank-1",
    [ValidateSet("auto", "dshow", "msmf")]
    [string]$CameraBackend = "auto",
    [switch]$ProbeCameras,
    [ValidateRange(1, 2147483647)]
    [int]$Every = 5,         # seconds per stored board reading: 5 while calibrating, 60 after
    [switch]$Fish,           # also fish activity + tracker; on an empty tank they record only noise
    [ValidateRange(1, 2147483647)]
    [int]$MaxFish = 4,
    [ValidatePattern('^[0-9.]+(,[0-9.]+){3}$')]
    [string]$Water = "0.02,0.04,0.90,0.84",
    [switch]$Upright,
    [switch]$Overhead,
    [switch]$DashboardOnly,
    [switch]$NoCamera,
    [switch]$ListPorts,
    [switch]$InstallCp210xDriver,
    [switch]$NoBrowser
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
    $dir = $dir.Replace("'", "''")
    $inner = "`$Host.UI.RawUI.WindowTitle = 'FISHUT $title'; Set-Location -LiteralPath '$dir'; $command"
    $encoded = [Convert]::ToBase64String([Text.Encoding]::Unicode.GetBytes($inner))
    $shell = (Get-Process -Id $PID).Path
    Start-Process $shell -ArgumentList "-NoExit", "-NoProfile", "-EncodedCommand", $encoded | Out-Null
    Write-Host "  launched $title"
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
    if (-not (Get-Command npm.cmd -ErrorAction SilentlyContinue) -or $v -notmatch '^v(\d+\.\d+\.\d+)$') { return $false }
    $version = [version]$Matches[1]
    ($version.Major -eq 20 -and $version -ge [version]'20.19.0') -or
        ($version.Major -eq 22 -and $version -ge [version]'22.13.0') -or
        ($version -ge [version]'23.5.0')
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
    if (-not (Get-Command Get-PnpDevice -ErrorAction SilentlyContinue)) { return }
    # USB-serial chips on ESP32 boards: CH340/CH9102 (1A86), CP210x (10C4), FTDI (0403), ESP32-S2/S3 USB (303A)
    $chips = "VID_1A86", "VID_10C4", "VID_0403", "VID_303A"
    @(Get-PnpDevice -Class Ports -PresentOnly -ErrorAction SilentlyContinue | Where-Object {
            $id = $_.InstanceId; [bool]($chips | Where-Object { $id -like "*$_*" })
        } | ForEach-Object { if ($_.FriendlyName -match '\((COM\d+)\)') { $Matches[1] } })
}

function Find-Cp210xWithoutPort {
    if (-not (Get-Command Get-PnpDevice -ErrorAction SilentlyContinue)) { return }
    Get-PnpDevice -PresentOnly -ErrorAction SilentlyContinue | Where-Object {
        $_.InstanceId -like 'USB\VID_10C4&*' -and
            ($_.InstanceId -like 'USB\VID_10C4&PID_EA60*' -or $_.FriendlyName -match 'CP210') -and
            $_.FriendlyName -notmatch '\(COM\d+\)'
    }
}

function Install-Cp210xDriver {
    $url = 'https://www.silabs.com/documents/public/software/CP210x_Universal_Windows_Driver.zip'
    $work = Join-Path ([IO.Path]::GetTempPath()) ("fishut-cp210x-" + [guid]::NewGuid())
    New-Item -ItemType Directory -Path $work | Out-Null
    try {
        $archive = Join-Path $work 'driver.zip'
        $package = Join-Path $work 'driver'
        Write-Host "Downloading the CP210x driver from Silicon Labs. Windows will ask for administrator approval to install it."
        Invoke-WebRequest -Uri $url -UseBasicParsing -TimeoutSec 60 -OutFile $archive
        Expand-Archive -LiteralPath $archive -DestinationPath $package
        $inf = @(Get-ChildItem -LiteralPath $package -Recurse -File -Filter 'silabser.inf')
        if ($inf.Count -ne 1) { throw "Expected one silabser.inf in the Silicon Labs package." }
        $installer = Join-Path $env:SystemRoot 'System32\pnputil.exe'
        $result = Start-Process -FilePath $installer -ArgumentList @('/add-driver', ('"{0}"' -f $inf[0].FullName), '/install') -Verb RunAs -Wait -PassThru
        if ($result.ExitCode -eq 3010) {
            Write-Warning "Windows requires a restart to finish installing the CP210x driver."
        } elseif ($result.ExitCode -ne 0) {
            throw "Windows driver installation returned exit code $($result.ExitCode)."
        }
    } finally {
        Remove-Item -LiteralPath $work -Recurse -Force -ErrorAction SilentlyContinue
    }
}

if ($ProbeCameras) {
    Install-Tool "Python 3.11+" "Python.Python.3.11" { Test-Python }
    if ((Invoke-Quiet { python -c "import cv2; print('ready')" }) -ne 'ready') {
        python -m pip install "opencv-python>=4.10"
        if ($LASTEXITCODE) { throw "Installing OpenCV failed." }
    }
    python "$root\ml\camera_stream.py" --probe --backend ($CameraBackend.ToLowerInvariant())
    if ($LASTEXITCODE) { throw "Camera preview failed. Check the output above." }
    return
}

$CameraBackend = $CameraBackend.ToLowerInvariant()
$startCamera = -not ($DashboardOnly -or $NoCamera)
if ($ListPorts -or $InstallCp210xDriver -or (-not $DashboardOnly -and $Port -and $Port -ne 'none')) {
    $needsDriver = @(Find-Cp210xWithoutPort)
    $installDriver = $InstallCp210xDriver
    if ($needsDriver.Count) {
        Write-Warning "Windows sees a CP210x USB-to-UART device without a COM port."
        if (-not $installDriver) {
            if ($ListPorts) {
                Write-Host "To install the Silicon Labs driver, run .\run.ps1 -InstallCp210xDriver -ListPorts"
            } elseif ($Port -eq 'auto') {
                $installDriver = (Read-Host "Download and install the Silicon Labs CP210x driver? [y/N]") -match '^(y|yes)$'
            }
        }
    }
    if ($installDriver) {
        try {
            Install-Cp210xDriver
        } catch {
            Write-Warning "CP210x driver installation failed. $($_.Exception.Message)"
            Write-Host "Driver downloads: https://www.silabs.com/software-and-tools/usb-to-uart-bridge-vcp-drivers"
        }
        if (@(Find-Cp210xWithoutPort).Count) {
            Write-Warning "A CP210x device still has no COM port. Reconnect the ESP32 and run .\run.ps1 -ListPorts again."
        }
    }
    $ports = @([System.IO.Ports.SerialPort]::GetPortNames() | Sort-Object -Unique)
    $available = if ($ports.Count) { $ports -join ', ' } else { 'none' }
    if ($ListPorts -or (-not $DashboardOnly -and $Port -eq 'auto')) {
        $boards = @(Find-Board | Where-Object { $ports -contains $_ } | Sort-Object -Unique)
        if ($ListPorts) {
            $recognized = if ($boards.Count) { $boards -join ', ' } else { 'none' }
            Write-Host "Available COM ports: $available"
            Write-Host "Recognized USB-serial ports: $recognized"
            return
        }
        if ($boards.Count -eq 1) {
            $Port = $boards[0]
            Write-Host "Recognized USB-serial adapter on $Port"
        } else {
            Write-Warning "Could not select one USB-serial adapter. Available COM ports: $available. Use -Port COMx to select the ESP32. Continuing without the bridge."
            $Port = ''
        }
    } elseif (-not $DashboardOnly -and $Port -and $Port -ne 'none' -and $ports -notcontains $Port) {
        Write-Warning "$Port is currently unavailable. Available COM ports: $available. The bridge will retry until the selected port is available."
    }
}
if ($DashboardOnly -or $Port -eq 'none') { $Port = '' }

if ($Fish -and -not $startCamera) {
    throw "-Fish requires the camera. Remove -NoCamera or -DashboardOnly to start tracking."
}

Write-Host "Checking requirements"
Install-Tool "Python 3.11+" "Python.Python.3.11" { Test-Python }
Install-Tool "Node.js 20.19+, 22.13+, or 23.5+" "OpenJS.NodeJS.LTS" { Test-Node }

# Separate stamps keep dashboard installs independent of camera and tracker packages.
$lists = @("$root\backend\requirements.txt")
$imports = "import fastapi, uvicorn, sqlalchemy, alembic, serial"
if ($startCamera) { $imports += "; import cv2" }
if ($Fish) {
    $lists += "$root\ml\requirements.txt"
    $imports += "; import torch, torchvision, supervision, trackers"
}
$pythonPath = Invoke-Quiet { python -c "import sys; print(sys.executable)" }
$want = (($lists | ForEach-Object { (Get-FileHash -LiteralPath $_).Hash }) -join ",") + "|" + $pythonPath
$stamp = if ($Fish) { "$root\.deps-stamp-fish" } else { "$root\.deps-stamp-backend" }
$have = if (Test-Path -LiteralPath $stamp) { (Get-Content -LiteralPath $stamp -Raw).Trim() } else { "" }
if ($want -ne $have -or (Invoke-Quiet { python -c "$imports; print('ready')" }) -ne 'ready') {
    Write-Host "Installing Python packages"
    if ($Fish -and (Invoke-Quiet { python -c "import torch, torchvision; print('ready')" }) -ne 'ready') {
        $indexes = if (Get-Command nvidia-smi -ErrorAction SilentlyContinue) { "cu128", "cu126", "cpu" } else { "cpu" }
        foreach ($index in $indexes) {
            python -m pip install torch torchvision --index-url "https://download.pytorch.org/whl/$index"
            if (-not $LASTEXITCODE) { break }
            Write-Warning "PyTorch installation failed from $index."
        }
        if ($LASTEXITCODE) { throw "Installing PyTorch failed." }
    }
    $pipArgs = @('install')
    foreach ($file in $lists) { $pipArgs += @('-r', $file) }
    if ($startCamera -and -not $Fish) { $pipArgs += 'opencv-python>=4.10' }
    python -m pip @pipArgs
    if ($LASTEXITCODE) { throw "Installing Python packages failed." }
    Set-Content -LiteralPath $stamp -Value $want
}

$stamp = "$root\.deps-stamp"
$want = (Get-FileHash -LiteralPath "$root\frontend\package-lock.json").Hash + "|" + (node --version)
$have = if (Test-Path -LiteralPath $stamp) { (Get-Content -LiteralPath $stamp -Raw).Trim() } else { "" }
if ($want -ne $have -or -not (Test-Path -LiteralPath "$root\frontend\node_modules\.bin\vite.cmd")) {
    Write-Host "Installing dashboard packages"
    npm.cmd ci --prefix "$root\frontend" --no-audit --no-fund
    if ($LASTEXITCODE) { throw "Installing dashboard packages failed." }
    Set-Content -LiteralPath $stamp -Value $want
}

function Wait-Http([string]$url, [string]$service, [scriptblock]$check) {
    $deadline = [DateTime]::UtcNow.AddSeconds(30)
    do {
        try {
            $response = Invoke-WebRequest -Uri $url -UseBasicParsing -TimeoutSec 2
            if (& $check $response) { return }
        } catch {
            # The process may still be starting.
        }
        Start-Sleep -Seconds 1
    } while ([DateTime]::UtcNow -lt $deadline)
    throw "$service did not respond as expected at $url. Check its window for startup errors or a port conflict."
}

$previousSimulationMode = $env:SIMULATION_MODE
try {
    $env:SIMULATION_MODE = "false"
    Write-Host "Database: migrations and the tank registration (safe to repeat)"
    Push-Location -LiteralPath "$root\backend"
    try {
        python -m alembic upgrade head
        if ($LASTEXITCODE) { throw "Database migration failed." }
        python scripts/seed.py --tank $Tank
        if ($LASTEXITCODE) { throw "Registering the tank failed." }
    } finally {
        Pop-Location
    }

    Write-Host "Starting:"
    Start-Part "API" "$root\backend" "python -m uvicorn app.main:app --host 127.0.0.1 --port 8000" 8000
} finally {
    $env:SIMULATION_MODE = $previousSimulationMode
}
Wait-Http "http://127.0.0.1:8000/health" "Live API" {
    param($response)
    $health = $response.Content | ConvertFrom-Json
    $health.status -eq 'ok' -and $health.database -eq 'ok' -and $health.simulation_mode -is [bool] -and -not $health.simulation_mode
}
if ($startCamera) { Start-Part "camera" $root "python ml/camera_stream.py --source $Camera --tank $Tank --backend $CameraBackend" 8081 }
if ($Port) { Start-Part "ESP32 board" "$root\backend" "python scripts/serial_bridge.py --port $Port --tank $Tank --every $Every" }
Start-Part "dashboard" "$root\frontend" "npm.cmd run dev -- --port 5173 --strictPort" 5173
if ($Fish) {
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

$dashboard = "http://localhost:5173"
Wait-Http $dashboard "dashboard" {
    param($response)
    $response.Content -like '*id="root"*' -and $response.Content -like '*/@vite/client*'
}
Write-Host "Dashboard: $dashboard/#/sensors"
if (-not $NoBrowser) { Start-Process "$dashboard/#/sensors" }
