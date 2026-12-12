param([string]$PackagePath = '')
$ErrorActionPreference = 'Stop'
$mfaRoot = Split-Path -Parent $PSScriptRoot
if (-not $PackagePath) { $PackagePath = Join-Path $mfaRoot 'upgrade-build' }
$mfaOutput = Join-Path $mfaRoot 'debug/mfa_upgrade/probe'
$mfaIntermediate = Join-Path $mfaRoot 'debug/mfa_upgrade/probe-obj/'
$env:DOTNET_CLI_TELEMETRY_OPTOUT = '1'
$env:DOTNET_SKIP_FIRST_TIME_EXPERIENCE = '1'
& dotnet build (Join-Path $PSScriptRoot 'mfa_probe/MfaProbe.csproj') --configfile (Join-Path $PSScriptRoot 'mfa_probe/NuGet.Config') "-p:BaseIntermediateOutputPath=$mfaIntermediate" -o $mfaOutput --nologo
if ($LASTEXITCODE -ne 0) { throw 'MFA probe build failed.' }
# 使用本机已有SDK8编译反射探针，由.NET10运行以加载官方GUI程序集。
$mfaConfigPath = Join-Path $mfaOutput 'MfaProbe.runtimeconfig.json'
$mfaRuntimeConfig = Get-Content -Raw -LiteralPath $mfaConfigPath | ConvertFrom-Json
$mfaRuntimeConfig.runtimeOptions.framework.version = '10.0.0'
$mfaRuntimeConfig.runtimeOptions.tfm = 'net10.0'
$mfaRuntimeConfig | ConvertTo-Json -Depth 20 | Set-Content -LiteralPath $mfaConfigPath -Encoding utf8
$mfaProbeResult = & dotnet (Join-Path $mfaOutput 'MfaProbe.dll') ([IO.Path]::GetFullPath($PackagePath))
if ($LASTEXITCODE -ne 0) { throw 'MFA input/model probe failed.' }
$mfaProbeResult | Set-Content -LiteralPath (Join-Path $mfaRoot 'debug/mfa_upgrade/gui_model_probe.json') -Encoding utf8
$mfaProbeResult | Write-Output
