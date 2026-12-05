# Builds Sanad-Setup.exe (SanadSetup.cs) with a payload zip inside it: the installer people download from the public
# GitHub Releases. Normally run for you by hub\public_repo.py (which makes the payload from the cleaned public tree):
#   powershell -ExecutionPolicy Bypass -File sanad\desktop\build_setup.ps1 -Payload <payload.zip> -Out <Sanad-Setup.exe>
param([Parameter(Mandatory = $true)][string]$Payload, [Parameter(Mandatory = $true)][string]$Out, [string]$Version = '1.0.0')
$ErrorActionPreference = 'Stop'
$fw = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319'
$icon = Join-Path $PSScriptRoot '..\web\brand\sanad.ico'
$src = Join-Path $env:TEMP 'SanadSetup.build.cs'
(Get-Content -LiteralPath (Join-Path $PSScriptRoot 'SanadSetup.cs') -Raw -Encoding UTF8) -replace '"1\.0\.0\.0"', "`"$Version.0`"" |
    Set-Content -LiteralPath $src -Encoding UTF8
$messages = & (Join-Path $fw 'csc.exe') /nologo /codepage:65001 /target:winexe /platform:x64 /optimize+ /warn:4 "/out:$Out" `
    "/win32icon:$icon" "/resource:$Payload,Sanad.Payload.zip" /reference:System.dll /reference:System.Core.dll `
    /reference:System.Drawing.dll /reference:System.Windows.Forms.dll "/reference:$fw\System.IO.Compression.dll" `
    "/reference:$fw\System.IO.Compression.FileSystem.dll" $src
$failed = $LASTEXITCODE -ne 0
Remove-Item -LiteralPath $src -ErrorAction SilentlyContinue
$messages | ForEach-Object { Write-Host $_ }
if ($failed) { throw 'Sanad Setup build failed.' }
if ($messages | Where-Object { $_ -match 'warning CS' }) { throw 'Sanad Setup build has warnings: fix them.' }
Get-Item -LiteralPath $Out
