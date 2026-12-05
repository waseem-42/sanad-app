# Starts the Sanad hub hidden every time you log in to Windows (shortcut in your Startup folder).
# Run:      powershell -ExecutionPolicy Bypass -File <this folder>\install_autostart.ps1
# Undo:     powershell -ExecutionPolicy Bypass -File <this folder>\install_autostart.ps1 -Remove
# Paths come from where this script sits, so moving the project folder only needs a re-run.
#           -Desktop also puts a "Sanad" shortcut on the desktop (Sanad-Setup.exe passes it)
param([switch]$Remove, [switch]$AppOnly, [switch]$Desktop)

$hub = Join-Path $PSScriptRoot "hub"
$startup = [Environment]::GetFolderPath('Startup')
$lnk = Join-Path $startup "Sanad.lnk"
$menuLnk = Join-Path ([Environment]::GetFolderPath('Programs')) "Sanad.lnk"    # Start menu: opens the Sanad app window
$deskLnk = Join-Path ([Environment]::GetFolderPath('Desktop')) "Sanad.lnk"     # -Desktop: the same, on the desktop
$ico = Join-Path $PSScriptRoot "web\brand\sanad.ico"                           # the cloud (hub\brand.py draws it)
if (-not $AppOnly) {
    Remove-Item (Join-Path $startup "Deck Hub.lnk") -ErrorAction SilentlyContinue   # name before the rename
}

if ($Remove) {
    if (-not $AppOnly) { Remove-Item -LiteralPath $lnk -ErrorAction SilentlyContinue }
    Remove-Item -LiteralPath $menuLnk -ErrorAction SilentlyContinue
    if (Test-Path -LiteralPath $deskLnk) {          # only our own desktop shortcut (it points into this folder)
        $t = (New-Object -ComObject WScript.Shell).CreateShortcut($deskLnk).TargetPath
        if ($t -and $t.StartsWith($PSScriptRoot, [StringComparison]::OrdinalIgnoreCase)) { Remove-Item -LiteralPath $deskLnk }
    }
    Write-Host "Removed Sanad shortcuts."
    return
}

# Start menu "Sanad": the native window when built. The tray opens the same window.
$desktop = Join-Path $PSScriptRoot 'desktop\build\Sanad.exe'
$edge = @("${env:ProgramFiles(x86)}\Microsoft\Edge\Application\msedge.exe", "$env:ProgramFiles\Microsoft\Edge\Application\msedge.exe") |
    Where-Object { Test-Path $_ } | Select-Object -First 1
$m = (New-Object -ComObject WScript.Shell).CreateShortcut($menuLnk)
if (Test-Path -LiteralPath $desktop) { $m.TargetPath = $desktop; $m.WorkingDirectory = Split-Path $desktop }
elseif ($edge) { $m.TargetPath = $edge; $m.Arguments = "--app=http://localhost:8765/admin" }
else { $m.TargetPath = "http://localhost:8765/admin" }
$m.Description = "Sanad"
if (Test-Path $ico) { $m.IconLocation = "$ico,0" }
$m.Save()
Write-Host "Created $menuLnk"
if ($Desktop) { Copy-Item -LiteralPath $menuLnk -Destination $deskLnk -Force; Write-Host "Created $deskLnk" }
if ($AppOnly) { return }

# Sanad.exe = pythonw renamed (one process called "Sanad" in Task Manager); falls back to pythonw.exe
$exe = "$hub\.venv\Scripts\Sanad.exe"
& "$hub\.venv\Scripts\python.exe" "$hub\make_exe.py"
if (-not (Test-Path $exe)) { $exe = "$hub\.venv\Scripts\pythonw.exe" }

$s = (New-Object -ComObject WScript.Shell).CreateShortcut($lnk)
$s.TargetPath = $exe
$s.Arguments = "`"$hub\main.py`""
$s.WorkingDirectory = $hub
$s.Description = "Sanad hub, tray icon and phone panel"
if (Test-Path $ico) { $s.IconLocation = "$ico,0" }
$s.Save()
Write-Host "Created $lnk"

# start it now too (skip if already running on port 8765)
if (-not (Get-NetTCPConnection -LocalPort 8765 -State Listen -ErrorAction SilentlyContinue)) {
    Start-Process -FilePath $exe -ArgumentList "`"$hub\main.py`"" -WorkingDirectory $hub -WindowStyle Hidden
    Write-Host "Sanad hub started."
} else {
    Write-Host "Sanad hub is already running."
}
