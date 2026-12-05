param(
    [string]$Sdk = "$env:LOCALAPPDATA\Android\Sdk",
    [string]$Jdk = $env:JAVA_HOME,
    [string]$BuildTools = '36.1.0',
    [string]$Platform = 'android-36.1'
)

$ErrorActionPreference = 'Stop'
if (-not $Jdk) {
    $Jdk = Get-ChildItem -LiteralPath "$env:USERPROFILE\.jdks" -Directory -Filter 'jdk-21*' |
        Sort-Object Name -Descending | Select-Object -First 1 -ExpandProperty FullName
}
if (-not $Jdk) { throw 'Set JAVA_HOME to a JDK or pass -Jdk.' }
$env:JAVA_HOME = $Jdk
$tools = Join-Path $Sdk "build-tools\$BuildTools"
$jar = Join-Path $Sdk "platforms\$Platform\android.jar"
$out = Join-Path $PSScriptRoot 'build'
$signing = Join-Path $PSScriptRoot 'signing'
$res = Join-Path $out 'res'
$gen = Join-Path $out 'gen'
$classes = Join-Path $out 'classes'
$dex = Join-Path $out 'dex'
# a clean copy of the resources and outputs each time: a file removed from res\ must not live on in the APK
Remove-Item -LiteralPath $res,$gen,$classes,$dex -Recurse -Force -ErrorAction SilentlyContinue
New-Item -Force -ItemType Directory -Path $out,$signing,$res,$gen,$classes,$dex | Out-Null

function Invoke-BuildTool($Exe, [string[]]$Arguments) {
    & $Exe @Arguments
    if ($LASTEXITCODE -ne 0) { throw "Android build failed in $(Split-Path -Leaf $Exe) ($LASTEXITCODE)." }
}

# res\ = styles (true black + Sanad Blue), the adaptive icon, the status-bar cloud. The icon's picture is the
# character (2026-12-04): hub\brand.py's app-foreground.png, copied in as drawable app_fg (the app's screens use it too).
Copy-Item -Path (Join-Path $PSScriptRoot 'res\*') -Destination $res -Recurse -Force
New-Item -Force -ItemType Directory -Path (Join-Path $res 'drawable-nodpi') | Out-Null
Copy-Item -LiteralPath (Join-Path $PSScriptRoot '..\web\brand\app-foreground.png') -Destination (Join-Path $res 'drawable-nodpi\app_fg.png') -Force
$compiled = Join-Path $out 'resources.zip'
$unsigned = Join-Path $out 'pocket-unsigned.apk'
$aligned = Join-Path $out 'pocket-aligned.apk'
$apk = Join-Path $out 'Sanad-Pocket.apk'
Invoke-BuildTool "$tools\aapt2.exe" @('compile','--dir',"$out\res",'-o',$compiled)
# Every build is a newer version (2026-12-04): versionCode = seconds since 2024-01-01 UTC (good until 2090), versionName = the
# manifest's name + the build time. The app's "Update now" compares versionCode with GET /api/pocket/latest (the hub
# reads Sanad-Pocket.json, written below), so a rebuilt APK reaches the phone without bumping anything by hand.
$builtAt = [DateTime]::UtcNow
$versionCode = [int][Math]::Floor(($builtAt - [DateTime]::new(2024, 1, 1, 0, 0, 0, [DateTimeKind]::Utc)).TotalSeconds)
$baseName = ([xml](Get-Content -LiteralPath "$PSScriptRoot\AndroidManifest.xml" -Raw)).manifest.versionName
$versionName = "$baseName.$($builtAt.ToLocalTime().ToString('yyMMdd.HHmm'))"
Invoke-BuildTool "$tools\aapt2.exe" @('link','-I',$jar,'--manifest',"$PSScriptRoot\AndroidManifest.xml",'--java',$gen,
    '--version-code',"$versionCode",'--version-name',$versionName,'--replace-version','-o',$unsigned,$compiled)
$sources = @(Get-ChildItem -LiteralPath $PSScriptRoot -File -Filter '*.java' | ForEach-Object FullName) +
    @(Get-ChildItem -LiteralPath $gen -Recurse -File -Filter '*.java' | ForEach-Object FullName)
Invoke-BuildTool "$Jdk\bin\javac.exe" (@('--release','8','-encoding','UTF-8','-Xlint:-options','-classpath',$jar,'-d',$classes) + $sources)
$classFiles = @(Get-ChildItem -LiteralPath $classes -Recurse -File -Filter '*.class' | ForEach-Object FullName)
Invoke-BuildTool "$tools\d8.bat" (@('--release','--lib',$jar,'--min-api','26','--output',$dex) + $classFiles)
Push-Location $dex
try { Invoke-BuildTool "$tools\aapt.exe" @('add',$unsigned,'classes.dex') }
finally { Pop-Location }
Invoke-BuildTool "$tools\zipalign.exe" @('-f','4',$unsigned,$aligned)

$keystore = Join-Path $signing 'pocket.p12'
$passwordFile = Join-Path $signing 'password.txt'
if (-not (Test-Path -LiteralPath $passwordFile)) {
    if (Test-Path -LiteralPath $keystore) { throw 'The existing Sanad Pocket signing key needs its password file.' }
    $bytes = New-Object byte[] 32
    $rng = [Security.Cryptography.RandomNumberGenerator]::Create()
    try { $rng.GetBytes($bytes) } finally { $rng.Dispose() }
    [IO.File]::WriteAllText($passwordFile, [Convert]::ToBase64String($bytes))
}
$env:SANAD_POCKET_SIGNING_PASSWORD = [IO.File]::ReadAllText($passwordFile).Trim()
try {
    if (-not (Test-Path -LiteralPath $keystore)) {
        Invoke-BuildTool "$Jdk\bin\keytool.exe" @('-genkeypair','-noprompt','-storetype','PKCS12','-keystore',$keystore,'-storepass:env','SANAD_POCKET_SIGNING_PASSWORD','-alias','pocket','-keyalg','RSA','-keysize','3072','-validity','10000','-dname','CN=Sanad Pocket')
    }
    Invoke-BuildTool "$tools\apksigner.bat" @('sign','--ks',$keystore,'--ks-key-alias','pocket','--ks-pass','env:SANAD_POCKET_SIGNING_PASSWORD','--out',$apk,$aligned)
    Invoke-BuildTool "$tools\apksigner.bat" @('verify','--verbose',$apk)
    $info = [ordered]@{ version_code = $versionCode; version_name = $versionName; built = $builtAt.ToString('o') }
    [IO.File]::WriteAllText((Join-Path $out 'Sanad-Pocket.json'), ($info | ConvertTo-Json))
    Write-Host "Sanad Pocket $versionName (versionCode $versionCode)"
} finally { Remove-Item Env:SANAD_POCKET_SIGNING_PASSWORD -ErrorAction SilentlyContinue }
Get-Item -LiteralPath $apk
