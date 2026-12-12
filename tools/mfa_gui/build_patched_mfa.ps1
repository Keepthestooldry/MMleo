param(
    [string]$SdkPath = 'D:\Dependencies\dotnet\runtime\10.0.404\dotnet.exe',
    [string]$CacheRoot = 'D:\Dependencies\dotnet',
    [string]$SourceArchive = 'D:\插件\MFAAvalonia\MFAAvalonia-v2.16.4-source.zip'
)
$ErrorActionPreference = 'Stop'
$mfaRepoRoot = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '../..'))
$mfaSourceRoot = Join-Path $mfaRepoRoot 'debug/mfa_gui_source/v2.16.4'
if (!(Test-Path -LiteralPath $SdkPath)) { throw 'Install the pinned .NET 10 SDK in D:\Dependencies first.' }
if ((Get-FileHash -LiteralPath $SourceArchive -Algorithm SHA256).Hash.ToLowerInvariant() -ne '4451efe9bd99c836c683354c6d3f9dbf5ddb25cc2e18f3b7c117730222452746') { throw 'Official source archive checksum mismatch.' }
if (!(Test-Path -LiteralPath $mfaSourceRoot)) {
    $mfaExtractRoot = Join-Path $mfaRepoRoot 'debug/mfa_gui_source/extract'
    Expand-Archive -LiteralPath $SourceArchive -DestinationPath $mfaExtractRoot
    $mfaExtracted = Join-Path $mfaExtractRoot 'MFAAvalonia-edfb87ac7a049a50b7921658cc206265c8b9e4e5'
    New-Item -ItemType Directory -Path $mfaSourceRoot -Force | Out-Null
    Copy-Item -Path (Join-Path $mfaExtracted '*') -Destination $mfaSourceRoot -Recurse
}
$mfaLocks = Join-Path $PSScriptRoot 'locks'
if (Test-Path -LiteralPath $mfaLocks) {
    foreach ($mfaLock in Get-ChildItem -LiteralPath $mfaLocks -Recurse -Filter packages.lock.json) {
        $mfaLockRelative = [IO.Path]::GetRelativePath($mfaLocks, $mfaLock.FullName)
        $mfaLockTarget = Join-Path $mfaSourceRoot $mfaLockRelative
        New-Item -ItemType Directory -Path ([IO.Path]::GetDirectoryName($mfaLockTarget)) -Force | Out-Null
        Copy-Item -LiteralPath $mfaLock.FullName -Destination $mfaLockTarget
    }
}
$env:DOTNET_ROOT = [IO.Path]::GetDirectoryName($SdkPath)
$env:DOTNET_CLI_HOME = Join-Path $CacheRoot 'cli-home'
$env:DOTNET_CLI_TELEMETRY_OPTOUT = '1'
$env:DOTNET_SKIP_FIRST_TIME_EXPERIENCE = '1'
$env:NUGET_PACKAGES = Join-Path $CacheRoot 'nuget/packages'
$env:NUGET_HTTP_CACHE_PATH = Join-Path $CacheRoot 'nuget/http-cache'
Push-Location $mfaRepoRoot
try {
    & './upgrade-build/python/python.exe' -B 'tools/mfa_gui/prepare_source.py'
    if ($LASTEXITCODE -ne 0) { throw 'MFA source patch failed.' }
    $mfaProject = Join-Path $mfaSourceRoot 'MFAAvalonia/MFAAvalonia.csproj'
    & $SdkPath restore $mfaProject -r win-x64 --configfile (Join-Path $mfaSourceRoot 'MFAAvalonia/NuGet.Config') --use-lock-file --locked-mode
    if ($LASTEXITCODE -ne 0) { throw 'MFA restore failed.' }
    & $SdkPath build $mfaProject --no-restore -c Release -r win-x64 --nologo
    if ($LASTEXITCODE -ne 0) { throw 'MFA build failed.' }
} finally { Pop-Location }
