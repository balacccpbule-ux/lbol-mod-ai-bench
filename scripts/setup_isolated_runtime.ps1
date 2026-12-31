param(
    [string]$ConfigPath = (Join-Path (Split-Path $PSScriptRoot -Parent) 'config.json'),
    [string]$RuntimeRoot = '',
    [string]$SteamGameDir = '',
    [switch]$ForceRecopy
)
$ErrorActionPreference = 'Stop'

if (!(Test-Path -LiteralPath $ConfigPath)) {
    throw "Missing config file: $ConfigPath (copy config.example.json to config.json and edit paths)"
}
$cfg = Get-Content -LiteralPath $ConfigPath -Raw -Encoding UTF8 | ConvertFrom-Json

if (!$RuntimeRoot) { $RuntimeRoot = $cfg.runtimeRoot }
if (!$SteamGameDir) { $SteamGameDir = $cfg.steamGameDir }

$rtFull = [IO.Path]::GetFullPath($RuntimeRoot).TrimEnd('\', '/')
$steamFull = [IO.Path]::GetFullPath($SteamGameDir).TrimEnd('\', '/')
if ($rtFull.StartsWith($steamFull, [StringComparison]::OrdinalIgnoreCase) -or $rtFull -match '(?i)steamapps[\\/]+common[\\/]+LBoL') {
    throw "REFUSED: RuntimeRoot cannot be inside Steam LBoL directory: $rtFull"
}

function Invoke-RoboCopy([string]$Src, [string]$Dst, [string[]]$Extra = @()) {
    New-Item -ItemType Directory -Path $Dst -Force | Out-Null
    $argsList = @($Src, $Dst, '/E', '/R:1', '/W:1', '/MT:8', '/XJ', '/NFL', '/NDL', '/NJH', '/NJS', '/NP') + $Extra
    & robocopy @argsList | Out-Null
    if ($LASTEXITCODE -ge 8) {
        throw "robocopy failed ($LASTEXITCODE): $Src -> $Dst"
    }
}

$repoRoot = Split-Path $PSScriptRoot -Parent
$manifestPath = Join-Path $rtFull 'native-io-patch-manifest.json'
$markerPath = Join-Path $rtFull 'analysis-runtime.json'
$locale = if ($cfg.defaultLocale) { $cfg.defaultLocale } else { 'ZhHans' }

if ($ForceRecopy -or !(Test-Path -LiteralPath $manifestPath)) {
    Write-Output "Copying engine files from $steamFull to $rtFull (no symlinks)..."
    New-Item -ItemType Directory -Path $rtFull -Force | Out-Null
    foreach ($f in @('LBoL.exe', 'UnityPlayer.dll', 'winhttp.dll', 'UnityCrashHandler64.exe', 'doorstop_config.ini')) {
        $src = Join-Path $steamFull $f
        if (!(Test-Path -LiteralPath $src -PathType Leaf)) { throw "Missing engine file: $src" }
        Copy-Item -LiteralPath $src -Destination (Join-Path $rtFull $f) -Force
    }
    foreach ($d in @('D3D12', 'MonoBleedingEdge', 'LBoL_Data')) {
        $srcDir = Join-Path $steamFull $d
        if (Test-Path -LiteralPath $srcDir) {
            Invoke-RoboCopy $srcDir (Join-Path $rtFull $d)
        }
    }

    $marker = @{
        schema = 'lbol-bench-runtime/v1'
        complete = $true
        linksUsed = $false
        sourceGameDir = $steamFull
        createdUtc = [DateTime]::UtcNow.ToString('o')
    } | ConvertTo-Json -Depth 5
    [IO.File]::WriteAllText($markerPath, $marker, [Text.UTF8Encoding]::new($false))

    $patcherExe = Join-Path $repoRoot 'dotnet\IsolationPatcher\bin\Release\net10.0\IsolationPatcher.exe'
    if (!(Test-Path -LiteralPath $patcherExe)) {
        throw "IsolationPatcher not built yet: $patcherExe (run dotnet build dotnet/IsolationPatcher -c Release)"
    }
    Write-Output "Running IsolationPatcher..."
    & $patcherExe $rtFull '--steam-dir' $steamFull '--locale' $locale
    if ($LASTEXITCODE -ne 0) { throw "IsolationPatcher failed with exit $LASTEXITCODE" }

    $sysSav = Join-Path $rtFull 'sys.sav.template'
    & $patcherExe '--make-sys-sav' $sysSav $rtFull '--locale' $locale '--steam-dir' $steamFull
    if ($LASTEXITCODE -ne 0) { throw "sys.sav generation failed with exit $LASTEXITCODE" }
} else {
    Write-Output "Reusing existing patched runtime at $rtFull (pass -ForceRecopy to rebuild engine copy)."
}

# Strip single-instance= so multiple isolated headless LBoL.exe processes can run concurrently
$bootSrc = Join-Path $rtFull 'LBoL_Data\boot.config'
$bootLines = [IO.File]::ReadAllLines($bootSrc) | Where-Object { $_ -notmatch '^\s*single-instance\s*=' }
[IO.File]::WriteAllLines((Join-Path $rtFull 'boot.config.multi'), $bootLines, [Text.UTF8Encoding]::new($false))

# Refresh bepinex_template cleanly
$bepTpl = Join-Path $rtFull 'bepinex_template'
if (Test-Path -LiteralPath $bepTpl) {
    if ((Get-Item -LiteralPath $bepTpl -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) {
        throw "Refused linked BepInEx template"
    }
    # Keep previous copies intact. A changed profile must never inherit old plugins.
    Rename-Item -LiteralPath $bepTpl -NewName ("previous-template-" + [guid]::NewGuid().ToString("N"))
}
New-Item -ItemType Directory -Path (Join-Path $bepTpl 'plugins') -Force | Out-Null

$coreSub = if ($cfg.workshopBepInExCoreSubdir) { $cfg.workshopBepInExCoreSubdir } else { 'core' }
$wsCore = Join-Path $cfg.workshopBepInExDir $coreSub
if (!(Test-Path -LiteralPath $wsCore)) { $wsCore = Join-Path $cfg.workshopBepInExDir 'core' }
Invoke-RoboCopy $wsCore (Join-Path $bepTpl 'core')
$wsCfg = Join-Path $cfg.workshopBepInExDir 'config'
if (Test-Path -LiteralPath $wsCfg) { Invoke-RoboCopy $wsCfg (Join-Path $bepTpl 'config') }

$extra = @($cfg.modDirectories | Where-Object { $_ })
$withMods = $cfg.modBuildDir -or $cfg.modDllName -or $extra.Count
if ($withMods -and $cfg.workshopSideloaderDir -and (Test-Path -LiteralPath $cfg.workshopSideloaderDir)) {
    Invoke-RoboCopy $cfg.workshopSideloaderDir (Join-Path $bepTpl 'plugins\EntitySideloader')
}

# With no external smoke DLL, build and install the in-repo native game bridge.
$external = ![string]::IsNullOrWhiteSpace($cfg.smokePluginDll)
$actualModSha = 'vanilla'
if ($cfg.modBuildDir -or $cfg.modDllName) {
    if (!$cfg.modBuildDir -or !$cfg.modDllName) { throw "Missing modBuildDir or modDllName" }
    $modDll = Join-Path $cfg.modBuildDir $cfg.modDllName
    if (!(Test-Path -LiteralPath $modDll -PathType Leaf)) { throw "Target mod DLL not found: $modDll" }
    $actualModSha = (Get-FileHash -LiteralPath $modDll -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($cfg.expectedModSha256 -and ($actualModSha -ne $cfg.expectedModSha256.ToLowerInvariant())) {
        throw "Mod DLL SHA-256 mismatch: $actualModSha (expected $($cfg.expectedModSha256))"
    }
    $pluginFolder = if ($cfg.modPluginFolderName) { $cfg.modPluginFolderName } else { 'TargetModLocal' }
    if ($pluginFolder -notmatch '^[A-Za-z0-9_-]+$') { throw "Invalid plugin folder" }
    Invoke-RoboCopy $cfg.modBuildDir (Join-Path $bepTpl "plugins\$pluginFolder")
}

# Explicit, trusted plugin packages only. Roots may contain asset bundles and dependencies.
$index = 0
foreach ($dir in $extra) {
    $sourceDir = (Get-Item -LiteralPath $dir -ErrorAction Stop).FullName
    if (!(Test-Path -LiteralPath $sourceDir -PathType Container) -or
        $rtFull.StartsWith($sourceDir, [StringComparison]::OrdinalIgnoreCase) -or
        $sourceDir.StartsWith($rtFull, [StringComparison]::OrdinalIgnoreCase) -or
        !(Get-ChildItem -LiteralPath $sourceDir -File -Filter '*.dll' -Recurse | Select-Object -First 1)) {
        throw "Expected an independent plugin directory containing DLLs: $sourceDir"
    }
    $index++
    Invoke-RoboCopy $sourceDir (Join-Path $bepTpl "plugins\Package$index")
}

$probeDll = if ($external) { $cfg.smokePluginDll } else {
    Join-Path $repoRoot 'dotnet\NativeAdventure\bin\Release\netstandard2.1\NativeAdventure.dll'
}
$capDll = Join-Path $repoRoot 'dotnet\SwarmCpuCap\bin\Release\netstandard2.1\SwarmCpuCap.dll'
foreach ($source in @($probeDll, $capDll)) {
    if (!(Test-Path -LiteralPath $source -PathType Leaf)) { throw "Build the missing plugin first: $source" }
}
$smokeDst = Join-Path $bepTpl 'plugins\BenchSmoke'
$capDst = Join-Path $bepTpl 'plugins\SwarmCpuCap'
New-Item -ItemType Directory -Path $smokeDst, $capDst -Force | Out-Null
Copy-Item -LiteralPath $probeDll -Destination $smokeDst -Force
Copy-Item -LiteralPath $capDll -Destination $capDst -Force

Write-Output "SETUP_OK: $rtFull"
Write-Output "  mod_sha256=$actualModSha"
Write-Output "  sys_sav=$(Test-Path (Join-Path $rtFull 'sys.sav.template'))"
Write-Output "  boot_config_multi=$(Test-Path (Join-Path $rtFull 'boot.config.multi'))"
