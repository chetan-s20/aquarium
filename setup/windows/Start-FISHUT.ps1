$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot

try {
    $node = Get-Command node.exe -ErrorAction SilentlyContinue
    $npm = Get-Command npm.cmd -ErrorAction SilentlyContinue
    if (-not $node -or -not $npm) { throw 'Install Node.js 22 LTS or newer and reopen this launcher.' }
    $nodeVersion = (& $node.Source -p 'process.versions.node').Trim()
    if ([version]$nodeVersion -lt [version]'22.12.0') { throw 'Install Node.js 22.12 or newer and reopen this launcher.' }

    $env:FISHUT_CONFIG = Join-Path $PSScriptRoot 'data\camera_check'
    & $node.Source .\check-connection.mjs
    if ($LASTEXITCODE -ne 0) { throw 'Fedora could not be reached. Contact the setup sender for the current relay files.' }

    $venvPython = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
    if (-not (Test-Path -LiteralPath $venvPython)) {
        $launcher = Get-Command py.exe -ErrorAction SilentlyContinue
        $python = Get-Command python.exe -ErrorAction SilentlyContinue
        if ($launcher) { & $launcher.Source -3.11 -m venv .venv }
        if (-not (Test-Path -LiteralPath $venvPython) -and $python) { & $python.Source -m venv .venv }
        if (-not (Test-Path -LiteralPath $venvPython)) { throw 'Install Python 3.11 for Windows and reopen this launcher.' }
    }
    & $venvPython -c 'from importlib.util import find_spec; raise SystemExit(not all(find_spec(n) for n in ("cv2", "numpy", "scipy", "serial", "supervision", "trackers")))'
    if ($LASTEXITCODE -ne 0) {
        Write-Host 'Installing Python packages. The first run may take a few minutes.'
        & $venvPython -m pip install -r .\requirements-sensor-node.txt
        if ($LASTEXITCODE -ne 0) { throw 'Python package installation failed. Check the connection and that Python 3.11 is installed.' }
    }
    if (-not (Test-Path -LiteralPath '.\frontend\node_modules\vite\bin\vite.js')) {
        Write-Host 'Installing the local dashboard packages.'
        & $npm.Source ci --prefix .\frontend --no-audit --no-fund
        if ($LASTEXITCODE -ne 0) { throw 'Dashboard package installation failed.' }
    }

    $ports = @([System.IO.Ports.SerialPort]::GetPortNames() | Sort-Object)
    if ($ports.Count -eq 0) { throw 'No COM port found. Plug in the ESP32 with a USB data cable and reopen this launcher.' }
    Write-Host ('Available serial ports: ' + ($ports -join ', '))
    Get-CimInstance Win32_SerialPort -ErrorAction SilentlyContinue | Format-Table DeviceID, Name
    $port = (Read-Host 'Enter the ESP32 COM port').Trim().ToUpperInvariant()
    if ($ports -notcontains $port) { throw 'That COM port is not available. Recheck Device Manager and try again.' }
    $camera = (Read-Host 'USB camera index (press Enter for 1)').Trim()
    if (-not $camera) { $camera = '1' }
    if ($camera -notmatch '^\d+$') { throw 'Enter a numeric camera index such as 1 or 0.' }

    $env:Path = (Split-Path -Parent $venvPython) + ';' + $env:Path
    $env:FISHUT_PORT = $port
    $env:FISHUT_CAMERA = $camera
    Write-Host 'Keep this window open while monitoring. Press Ctrl+C to stop.'
    Write-Host 'Local preview: http://127.0.0.1:8081/tank-1.mjpg'
    Write-Host 'Live dashboard: https://fishut-one.vercel.app/#/sensors'
    & $node.Source .\sensor-node.mjs
    exit $LASTEXITCODE
} catch {
    Write-Host $_.Exception.Message -ForegroundColor Red
    exit 1
}
