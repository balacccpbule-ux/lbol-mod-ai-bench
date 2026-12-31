param([string]$ConfigPath = (Join-Path (Split-Path $PSScriptRoot -Parent) 'config.json'))
$ErrorActionPreference = 'Stop'
$cfg = Get-Content -LiteralPath $ConfigPath -Raw -Encoding UTF8 | ConvertFrom-Json
$repo = Split-Path $PSScriptRoot -Parent
$core = Join-Path $cfg.workshopBepInExDir $cfg.workshopBepInExCoreSubdir
if (!(Test-Path -LiteralPath $core)) { $core = Join-Path $cfg.workshopBepInExDir 'core' }
foreach ($file in @((Join-Path $core 'BepInEx.dll'), (Join-Path $cfg.steamGameDir 'LBoL_Data\Managed\LBoL.Core.dll'))) {
    if (!(Test-Path -LiteralPath $file -PathType Leaf)) { throw "Missing local reference: $file" }
}
foreach ($project in 'IsolationPatcher','SwarmCpuCap','NativeAdventure') {
    dotnet build (Join-Path $repo "dotnet\$project") -c Release --nologo "-p:LbolGameDir=$($cfg.steamGameDir)" "-p:LbolBepInExDir=$core"
    if ($LASTEXITCODE -ne 0) { throw "Failed to build $project" }
}
