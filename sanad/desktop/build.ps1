# Builds Sanad for Windows: sanad\desktop\build\Sanad.exe (+ the WebView2 DLLs it needs next to it).
# Run: powershell -ExecutionPolicy Bypass -File sanad\desktop\build.ps1
# Needs only Windows: the .NET Framework C# compiler (csc.exe) and the WebView2 SDK from NuGet (downloaded once).
$ErrorActionPreference = 'Stop'
$PackageVersion = '1.0.4370.26'
$output = Join-Path $PSScriptRoot 'build'
New-Item -ItemType Directory -Force -Path $output | Out-Null
$package = Join-Path $output 'webview2.nupkg'
if (-not (Test-Path -LiteralPath $package)) {
    $url = "https://api.nuget.org/v3-flatcontainer/microsoft.web.webview2/$PackageVersion/microsoft.web.webview2.$PackageVersion.nupkg"
    & (Join-Path $env:WINDIR 'System32\curl.exe') --fail --location --silent --show-error $url --output "$package.download"
    if ($LASTEXITCODE -ne 0) { throw 'Could not download the WebView2 SDK from NuGet.' }
    Move-Item -LiteralPath "$package.download" -Destination $package -Force
}
$sdk = Join-Path $output 'webview2-sdk'
New-Item -ItemType Directory -Force -Path $sdk | Out-Null
& (Join-Path $env:WINDIR 'System32\tar.exe') -xf $package -C $sdk lib/net462/Microsoft.Web.WebView2.Core.dll lib/net462/Microsoft.Web.WebView2.WinForms.dll runtimes/win-x64/native/WebView2Loader.dll NOTICE.txt LICENSE.txt
if ($LASTEXITCODE -ne 0) { throw 'Could not unpack the WebView2 SDK.' }
$core = Join-Path $sdk 'lib\net462\Microsoft.Web.WebView2.Core.dll'
$forms = Join-Path $sdk 'lib\net462\Microsoft.Web.WebView2.WinForms.dll'
$loader = Join-Path $sdk 'runtimes\win-x64\native\WebView2Loader.dll'
foreach ($file in @($core, $forms, $loader)) {
    if (-not (Test-Path -LiteralPath $file)) { throw "WebView2 SDK file missing: $file" }
}
$exe = Join-Path $output 'Sanad.exe'
$icon = Join-Path $PSScriptRoot '..\web\brand\sanad.ico'
$cloud = Join-Path $PSScriptRoot '..\web\brand\app-foreground.png'          # the character on the connecting screen
foreach ($file in @($icon, $cloud)) {
    if (-not (Test-Path -LiteralPath $file)) { throw "Brand file missing: $file (run: cd sanad\hub; uv run python brand.py)" }
}
$compiler = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
$messages = & $compiler /nologo /codepage:65001 /target:winexe /platform:x64 /optimize+ /warn:4 "/out:$exe" "/win32icon:$icon" `
    "/resource:$cloud,Sanad.Cloud.png" /reference:System.dll /reference:System.Core.dll /reference:System.Drawing.dll `
    /reference:System.Windows.Forms.dll "/reference:$core" "/reference:$forms" (Join-Path $PSScriptRoot 'SanadDesktop.cs')
$failed = $LASTEXITCODE -ne 0
$messages | ForEach-Object { Write-Host $_ }
if ($failed) { throw 'Sanad desktop build failed.' }
if ($messages | Where-Object { $_ -match 'warning CS' }) { throw 'Sanad desktop build has warnings: fix them.' }
Copy-Item -LiteralPath $core,$forms,$loader -Destination $output -Force
Get-Item -LiteralPath $exe
