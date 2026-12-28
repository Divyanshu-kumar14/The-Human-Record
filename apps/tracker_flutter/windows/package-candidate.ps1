param([switch]$Smoke)

$ErrorActionPreference = 'Stop'
if ($env:GITHUB_ACTIONS -ne 'true' -or !$env:RUNNER_TEMP) {
    throw 'Run this script on the configured Windows Actions runner.'
}

$appEnvironment = 'demo'
if (!$Smoke) {
    $appEnvironment = 'staging'
    $config = Get-Content lib/app/app_config.dart -Raw
    if ($config -cnotmatch "(?m)^const _stagingOrigin = 'https://([^/' :]+)';\r?$" -or
        $Matches[1] -match '(?:^|\.)(?:invalid|localhost|example|test)$') {
        throw 'Configure the approved HTTPS staging origin before building a candidate.'
    }

    $publisher = $env:WINDOWS_PUBLISHER
    $timestampUrl = $env:WINDOWS_TIMESTAMP_URL
    if (!$publisher -or $timestampUrl -cnotmatch '^https://[^\s]+$' -or
        !$env:WINDOWS_SIGNING_PFX_BASE64 -or !$env:WINDOWS_SIGNING_PFX_PASSWORD) {
        throw 'Configure the approved publisher, HTTPS timestamp service and signing identity in windows-staging.'
    }
    $pfxBase64 = $env:WINDOWS_SIGNING_PFX_BASE64
    $pfxPassword = ConvertTo-SecureString $env:WINDOWS_SIGNING_PFX_PASSWORD -AsPlainText -Force
    Remove-Item Env:WINDOWS_SIGNING_PFX_BASE64, Env:WINDOWS_SIGNING_PFX_PASSWORD
}

function Invoke-Native($File, [string[]]$Arguments) {
    & $File @Arguments
    if ($LASTEXITCODE -ne 0) { throw "$File failed with exit code $LASTEXITCODE." }
}

$vswhere = "${env:ProgramFiles(x86)}\Microsoft Visual Studio\Installer\vswhere.exe"
$vsVersion = Invoke-Native $vswhere @('-latest', '-requires', 'Microsoft.VisualStudio.Component.VC.Tools.x86.x64', '-property', 'installationVersion')
if ($vsVersion -notmatch '^18\.') { throw 'Visual Studio 2026 with x64 C++ tools is required.' }
$sdk = "${env:ProgramFiles(x86)}\Windows Kits\10\bin\10.0.26100.0\x64"
$makeAppx = Join-Path $sdk 'makeappx.exe'
$signTool = Join-Path $sdk 'signtool.exe'
if (!(Test-Path $makeAppx) -or !(Test-Path $signTool)) { throw 'Windows SDK 10.0.26100.0 tools are required.' }
Write-Host "Runner: $env:ImageVersion, Visual Studio: $vsVersion, packaging SDK: 10.0.26100.0"

if ((Get-Content pubspec.yaml -Raw) -cnotmatch '(?m)^version: [^\r\n+]+\+(\d+)\r?$') {
    throw 'Missing Flutter package build number.'
}
$build = [int]$Matches[1]
if ($build -lt 2 -or $build -gt 65535) { throw 'Build number must be between 2 and 65535.' }

Invoke-Native flutter @('build', 'windows', '--release', '--no-pub', "--dart-define=APP_ENV=$appEnvironment")
$bundle = 'build/windows/x64/runner/Release'
foreach ($file in 'tracker_flutter.exe', 'flutter_windows.dll', 'data/app.so', 'data/flutter_assets', 'msvcp140.dll', 'vcruntime140.dll', 'vcruntime140_1.dll') {
    if (!(Test-Path (Join-Path $bundle $file))) { throw "Incomplete Flutter bundle. Missing $file." }
}

$temporary = New-Item -ItemType Directory -Path (Join-Path $env:RUNNER_TEMP ([guid]::NewGuid()))
$payload = New-Item -ItemType Directory -Path (Join-Path $temporary 'payload')
$out = if ($Smoke) { $temporary.FullName } else {
    (New-Item -ItemType Directory -Path (Join-Path $env:RUNNER_TEMP 'windows-staging-candidate')).FullName
}
$msix = Join-Path $out 'TheHumanRecord-x64.msix'
$manifest = [xml](Get-Content windows/package/AppxManifest.xml -Raw)
$certificate = $null
$installed = $null
$app = $null

function Pack-AndSign([string]$Path, [int]$BuildNumber) {
    $manifest.Package.Identity.Version = "1.0.$BuildNumber.0"
    $manifest.Save((Join-Path $payload 'AppxManifest.xml'))
    Invoke-Native $makeAppx @('pack', '/h', 'SHA256', '/d', $payload.FullName, '/p', $Path)
    $arguments = @('sign', '/fd', 'SHA256', '/sha1', $certificate.Thumbprint)
    if (!$Smoke) { $arguments += @('/tr', $timestampUrl, '/td', 'SHA256') }
    Invoke-Native $signTool ($arguments + @($Path))
}

try {
    Copy-Item "$bundle/*" $payload -Recurse
    $assets = New-Item -ItemType Directory -Path (Join-Path $payload 'Assets')
    Copy-Item windows/package/*.png $assets
    if ($Smoke) {
        $publisher = 'CN=The Human Record CI'
        $manifest.Package.Identity.Name = 'TheHumanRecord.Tracker.Smoke'
        $certificate = New-SelfSignedCertificate -Type CodeSigningCert -Subject $publisher -CertStoreLocation Cert:\CurrentUser\My
        $publicCertificate = Join-Path $temporary 'smoke.cer'
        Export-Certificate -Cert $certificate -FilePath $publicCertificate | Out-Null
        Import-Certificate -FilePath $publicCertificate -CertStoreLocation Cert:\LocalMachine\TrustedPeople | Out-Null
    } else {
        $pfx = Join-Path $temporary 'distribution.pfx'
        [IO.File]::WriteAllBytes($pfx, [Convert]::FromBase64String($pfxBase64))
        $certificate = Import-PfxCertificate -FilePath $pfx -Password $pfxPassword -CertStoreLocation Cert:\CurrentUser\My |
            Where-Object HasPrivateKey
        Remove-Item $pfx
        if (@($certificate).Count -ne 1 -or $certificate.Subject -cne $publisher) {
            throw 'The signing identity must have one private key and match the approved MSIX publisher exactly.'
        }
    }
    $manifest.Package.Identity.Publisher = $publisher

    Pack-AndSign $msix $build
    if ($Smoke) {
        $previous = Join-Path $temporary 'previous.msix'
        Pack-AndSign $previous ($build - 1)
        Add-AppxPackage -Path $previous
        $installed = Get-AppxPackage -Name $manifest.Package.Identity.Name
        if ($installed.Version -ne "1.0.$($build - 1).0") { throw 'Clean MSIX install did not register the package.' }
        Add-AppxPackage -Path $msix
        $installed = Get-AppxPackage -Name $manifest.Package.Identity.Name
        if ($installed.Version -ne "1.0.$build.0") { throw 'MSIX update did not register the new version.' }
        Start-Process explorer.exe -ArgumentList "shell:AppsFolder\$($installed.PackageFamilyName)!Tracker"
        for ($attempt = 0; $attempt -lt 30 -and !$app; $attempt++) {
            Start-Sleep -Seconds 1
            $app = Get-Process tracker_flutter -ErrorAction SilentlyContinue |
                Where-Object Path -EQ (Join-Path $installed.InstallLocation 'tracker_flutter.exe')
        }
        if (!$app) { throw 'The updated MSIX did not launch.' }
        Start-Sleep -Seconds 3
        $app.Refresh()
        if ($app.HasExited) { throw 'The updated MSIX exited after launch.' }
        Write-Host 'MSIX clean install, update and launch passed.'
    } else {
        Invoke-Native $signTool @('verify', '/pa', '/tw', $msix)
        $graph = Invoke-Native dart @('pub', 'deps', '--json')
        [IO.File]::WriteAllLines((Join-Path $out 'dart-dependencies.json'), [string[]]$graph)
        $hash = (Get-FileHash $msix -Algorithm SHA256).Hash.ToLowerInvariant()
        "$hash  $([IO.Path]::GetFileName($msix))" | Set-Content -Encoding ASCII (Join-Path $out 'SHA256SUMS')
    }
} finally {
    if ($app -and !$app.HasExited) { $app | Stop-Process }
    if ($installed) { Remove-AppxPackage -Package $installed.PackageFullName }
    foreach ($item in $certificate) {
        if ($Smoke) {
            Remove-Item "Cert:\LocalMachine\TrustedPeople\$($item.Thumbprint)" -ErrorAction SilentlyContinue
        }
        Remove-Item "Cert:\CurrentUser\My\$($item.Thumbprint)" -ErrorAction SilentlyContinue
    }
    Remove-Item $temporary -Recurse -Force
}
