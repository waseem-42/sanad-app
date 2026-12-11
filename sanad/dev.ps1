# Sanad's command runner: one place for the everyday dev commands.
# Run:   powershell -ExecutionPolicy Bypass -File sanad\dev.ps1 <command> [extra args]
#        (from any folder; Windows PowerShell 5.1 or newer)
# Commands:
#   help          this list (the default)
#   run           start the hub in this window, for development. Refuses when a hub already runs
#                 (the Local\Sanad.Hub mutex or port 8765): restart that one from /admin or the tray instead.
#   test          unit tests (pytest in hub\). Extra args go to pytest:  dev.ps1 test -k share
#   eval          does the local model pick the right tool? eval_jarvis.py --repeat 3 (needs Bionic, ~3 min).
#                 Extra args go to the eval:  dev.ps1 eval --only screen
#   build-pc      the Windows app: desktop\build\Sanad.exe
#   build-phone   Sanad Pocket: android\build\Sanad-Pocket.apk (extra args go to android\build.ps1)
#   build         both builds
#   graph         refresh the code graph ("the brain"): graphify update . at the repo root
#   lint          ruff with the project's bug-finding rules (hub\pyproject.toml [tool.ruff]); extra args go to it
#   check         lint + tests + both builds (stops at the first failure)
#   tokens        Claude Code usage for this project: which sessions, files and tools cost the most
#                 (hub\token_report.py). Extra args go to it:  dev.ps1 tokens --days 7
#   github        is this PC in sync with GitHub (the private repo)?
#   publish       upload to GitHub: saves edited files as a commit, checks that no key, password or backup goes,
#                 runs the tests when code changed, pushes (hub\github_sync.py; /admin -> PC -> System -> GitHub)
#   update        get GitHub's newer version (rebuilds the phone app if it changed; restart the hub after)
#   public        the PUBLIC copy (waseem-42/sanad-app): tests, the Windows app build, then hub\public_repo.py
#                 publish (it uses the last Sanad Pocket build: run build-phone first for a new APK).
#                 Extra args go to it:  dev.ps1 public --version 1.0.1 --release   (makes a GitHub Release with
#                 Sanad-Setup.exe + Sanad-Pocket.apk). Only cleaned files go; a private value stops everything.
# Python: hub\.venv\Scripts\python.exe (made by `uv sync` in hub\). Set $env:SANAD_PYTHON to use another one.
param([string]$Command = 'help')     # everything after the command is in $args (passed through)

$Rest = @($args)
$Sanad = $PSScriptRoot
$Hub = Join-Path $Sanad 'hub'
$Repo = Split-Path -Parent $Sanad

function Show-Help {
    Get-Content -LiteralPath $PSCommandPath | Where-Object { $_ -match '^#' } | ForEach-Object { $_ -replace '^# ?', '' }
}

function Get-Python {
    if ($env:SANAD_PYTHON) { return $env:SANAD_PYTHON }
    $venv = Join-Path $Hub '.venv\Scripts\python.exe'
    if (Test-Path -LiteralPath $venv) { return $venv }
    Write-Host "No hub Python at $venv. Run 'uv sync' in $Hub first (or set SANAD_PYTHON)."
    exit 1
}

function Invoke-Python([string[]]$Arguments) {
    $python = Get-Python
    Push-Location $Hub
    try {
        & $python @Arguments | Out-Host
        $code = $LASTEXITCODE
    } finally {
        Pop-Location
    }
    return $code
}

function Invoke-Script([string]$Path, [string[]]$Arguments) {
    & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $Path @Arguments | Out-Host
    return $LASTEXITCODE
}

function Test-HubRunning {
    $mutex = $null
    if ([System.Threading.Mutex]::TryOpenExisting('Local\Sanad.Hub', [ref]$mutex)) {
        $mutex.Dispose()
        return $true
    }
    $listening = Get-NetTCPConnection -LocalPort 8765 -State Listen -ErrorAction SilentlyContinue
    return [bool]$listening
}

function Invoke-Run {
    if (Test-HubRunning) {
        Write-Host 'A Sanad hub is already running (http://localhost:8765/admin).'
        Write-Host 'Restart it from /admin or the tray menu instead of starting a second one.'
        return 0
    }
    Write-Host 'Starting the hub in this window (Ctrl+C stops it). Log: sanad\logs\hub.log'
    return (Invoke-Python @('main.py'))
}

function Invoke-Test([string[]]$Extra) {
    return (Invoke-Python (@('-m', 'pytest', '-q') + $Extra))
}

function Invoke-Lint([string[]]$Extra) {
    return (Invoke-Python (@('-m', 'ruff', 'check', '.') + $Extra))
}

function Invoke-Eval([string[]]$Extra) {
    return (Invoke-Python (@('eval_jarvis.py', '--repeat', '3') + $Extra))
}

function Invoke-BuildPc {
    return (Invoke-Script (Join-Path $Sanad 'desktop\build.ps1') @())
}

function Invoke-BuildPhone([string[]]$Extra) {
    return (Invoke-Script (Join-Path $Sanad 'android\build.ps1') $Extra)
}

function Invoke-Graph {
    if (-not (Get-Command graphify -ErrorAction SilentlyContinue)) {
        Write-Host 'graphify is not installed: uv tool install "graphifyy[mcp,watch]"'
        return 1
    }
    Push-Location $Repo
    try {
        & graphify update . | Out-Host
        $code = $LASTEXITCODE
    } finally {
        Pop-Location
    }
    return $code
}

function Invoke-Steps([scriptblock[]]$Steps) {
    foreach ($step in $Steps) {
        $code = & $step
        if ($code -ne 0) { return $code }
    }
    return 0
}

switch ($Command.ToLowerInvariant()) {
    'help'        { Show-Help; $code = 0 }
    'run'         { $code = Invoke-Run }
    'test'        { $code = Invoke-Test $Rest }
    'eval'        { $code = Invoke-Eval $Rest }
    'build-pc'    { $code = Invoke-BuildPc }
    'build-phone' { $code = Invoke-BuildPhone $Rest }
    'build'       { $code = Invoke-Steps @({ Invoke-BuildPc }, { Invoke-BuildPhone @() }) }
    'graph'       { $code = Invoke-Graph }
    'tokens'      { $code = Invoke-Python (@('token_report.py') + $Rest) }
    'lint'        { $code = Invoke-Lint $Rest }
    'check'       { $code = Invoke-Steps @({ Invoke-Lint @() }, { Invoke-Test $Rest }, { Invoke-BuildPc }, { Invoke-BuildPhone @() }) }
    'github'      { $code = Invoke-Python @('github_sync.py', 'status') }
    'publish'     { $code = Invoke-Python @('github_sync.py', 'upload') }      # it runs the tests itself (step 2.4)
    'update'      { $code = Invoke-Python @('github_sync.py', 'update') }
    'public'      { $code = Invoke-Steps @({ Invoke-Test @() }, { Invoke-BuildPc }, { Invoke-Python (@('public_repo.py', 'publish') + $Rest) }) }
    default {
        Write-Host "Unknown command: $Command"
        Write-Host ''
        Show-Help
        $code = 1
    }
}
if ($code -ne 0) { Write-Host "dev.ps1 $Command failed (exit $code)." }
exit $code
