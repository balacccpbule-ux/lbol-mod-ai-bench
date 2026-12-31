param(
    [Parameter(Mandatory)][ValidatePattern('^[A-Za-z0-9_-]+$')][string]$WorkerId,
    [Parameter(Mandatory)][int]$Seed,
    [Parameter(Mandatory)][ValidatePattern('^[A-Za-z0-9_-]+$')][string]$Kit,
    [string]$Mode = 'coach',
    [int]$Fights = 999,
    [string]$PlayerId = '',
    [scriptblock]$BeforeStart,
    [ValidateSet('Desk', 'Rules', 'List')][string]$Controller = 'Desk',
    [double]$MinFreeRamGB = 3.0,
    [string]$ConfigPath = (Join-Path (Split-Path $PSScriptRoot -Parent) 'config.json'),
    [string]$RuntimeRoot = '',
    [string]$RunsRoot = ''
)
$ErrorActionPreference = 'Stop'

$cfg = $null
if (Test-Path -LiteralPath $ConfigPath) {
    $cfg = Get-Content -LiteralPath $ConfigPath -Raw -Encoding UTF8 | ConvertFrom-Json
}
if (!$RuntimeRoot) {
    if ($cfg -and $cfg.runtimeRoot) { $RuntimeRoot = $cfg.runtimeRoot } else { throw "Provide -RuntimeRoot or config.json" }
}
if (!$RunsRoot) {
    if ($cfg -and $cfg.runsRoot) { $RunsRoot = $cfg.runsRoot } else { throw "Provide -RunsRoot or config.json" }
}

$swarmRoot = [IO.Path]::GetFullPath($RunsRoot).TrimEnd('\', '/')
$drainFlag = Join-Path $swarmRoot 'DRAIN_STOP_NEW.flag'
if (Test-Path -LiteralPath $drainFlag) {
    throw "Refused: DRAIN_STOP_NEW.flag active (draining existing workers only)"
}

$rtFull = [IO.Path]::GetFullPath($RuntimeRoot).TrimEnd('\', '/')
$native = $cfg -and !$cfg.smokePluginDll
if ($native) {
    if (!$PlayerId) { $PlayerId = $cfg.playerId }
    if ($Controller -ne 'List' -and ([string]::IsNullOrWhiteSpace($PlayerId) -or $PlayerId -match '[\x00-\x1f]')) {
        throw "Supply a player ID from -ListPlayers"
    }
    $profileTag = $cfg.probeProfile
    if (!$profileTag -or $profileTag -in 'Auto','Vanilla') {
        $profileTag = switch -CaseSensitive ($PlayerId) {
            'TianziPlayer' { 'Tianzi' }
            'PlayerYoumu' { 'Youmu' }
            'KijinSeijaMod' { 'Seija' }
            'TenkyuChimataMod' { 'Chimata' }
            default { 'Generic' }
        }
    }
    if ($Kit -cnotin 'A','B' -or $Seed -lt 0 -or $Mode -ne 'coach' -or $Fights -ne 999) {
        throw "NativeAdventure uses one complete coach run. Use A/B, a nonnegative seed and Fights=999."
    }
    foreach ($file in @('BenchSmoke\NativeAdventure.dll','SwarmCpuCap\SwarmCpuCap.dll')) {
        if (!(Test-Path -LiteralPath (Join-Path $rtFull "bepinex_template\plugins\$file") -PathType Leaf)) {
            throw "Missing $file. Re-run setup_isolated_runtime.ps1."
        }
    }
}
$exePath = Join-Path $rtFull 'LBoL.exe'

# 1. Verify patched runtime integrity hashes
$manifestPath = Join-Path $rtFull 'native-io-patch-manifest.json'
if (!(Test-Path -LiteralPath $manifestPath)) { throw "Missing patch manifest: $manifestPath" }
$manifest = Get-Content -LiteralPath $manifestPath -Raw -Encoding UTF8 | ConvertFrom-Json
foreach ($prop in $manifest.files.PSObject.Properties) {
    $fp = Join-Path $rtFull ($prop.Name -replace '/', '\')
    if (!(Test-Path -LiteralPath $fp)) { throw "Patched file missing: $fp" }
    $actual = (Get-FileHash -LiteralPath $fp -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($actual -ne $prop.Value.sha256) { throw "Patched DLL hash mismatch for $fp" }
}

# 2. Never collide with a player's Steam LBoL.exe session
foreach ($proc in @(Get-Process -Name 'LBoL' -ErrorAction SilentlyContinue)) {
    $procPath = $null
    try { $procPath = $proc.Path } catch { }
    if (!$procPath -or ![string]::Equals([IO.Path]::GetFullPath($procPath), [IO.Path]::GetFullPath($exePath), [StringComparison]::OrdinalIgnoreCase)) {
        throw "Refused: foreign LBoL.exe running (PID=$($proc.Id), Path=$procPath)"
    }
}

# 3. Enforce physical RAM headroom
$os = Get-CimInstance Win32_OperatingSystem
$freeGB = $os.FreePhysicalMemory / 1MB
if ($freeGB -lt $MinFreeRamGB) {
    throw ("Refused: free RAM {0:N2} GB < threshold {1:N2} GB" -f $freeGB, $MinFreeRamGB)
}

# 4. Prepare isolated per-worker directory (recommend pure ASCII path for Unity)
$workerDir = Join-Path $swarmRoot $WorkerId
if (Test-Path -LiteralPath $workerDir) {
    throw "Worker directory already exists: $workerDir"
}
$outDir = Join-Path $workerDir 'out'
$saveDir = Join-Path $outDir 'save'
$runDir = Join-Path $outDir ("runs\" + $WorkerId)
$bepDst = Join-Path $workerDir 'BepInEx'
$tmpDir = Join-Path $workerDir 'tmp'
New-Item -ItemType Directory -Path $saveDir, $runDir, $tmpDir -Force | Out-Null

$bepTpl = Join-Path $rtFull 'bepinex_template'
& robocopy $bepTpl $bepDst /E /R:1 /W:1 /MT:4 /NFL /NDL /NJH /NJS /NP | Out-Null
if ($LASTEXITCODE -ge 8) { throw "robocopy bepinex_template failed ($LASTEXITCODE)" }

Copy-Item -LiteralPath (Join-Path $rtFull 'boot.config.multi') -Destination (Join-Path $workerDir 'boot.config') -Force
Copy-Item -LiteralPath (Join-Path $rtFull 'sys.sav.template') -Destination (Join-Path $saveDir 'sys.sav') -Force
[IO.File]::WriteAllText((Join-Path $runDir 'plan.txt'), "$Seed $Kit`n", [Text.UTF8Encoding]::new($false))

# Bind the policy checkpoint to the actual game copy, plugins and launch rules.
if ($native) {
    $artifacts = [ordered]@{}
    foreach ($relative in @('LBoL.exe', 'UnityPlayer.dll', 'LBoL_Data\Managed\LBoL.Base.dll',
                             'LBoL_Data\Managed\LBoL.Core.dll', 'LBoL_Data\Managed\LBoL.Presentation.dll',
                             'LBoL_Data\Managed\LbolIsolationGuard.dll','sys.sav.template')) {
        $fp = Join-Path $rtFull $relative
        $artifacts[$relative] = (Get-FileHash -LiteralPath $fp -Algorithm SHA256).Hash.ToLowerInvariant()
    }
    foreach ($file in (Get-ChildItem -LiteralPath $bepDst -Recurse -File -Filter '*.dll' | Sort-Object FullName)) {
        $relative = $file.FullName.Substring($workerDir.Length + 1)
        $artifacts[$relative] = (Get-FileHash -LiteralPath $file.FullName -Algorithm SHA256).Hash.ToLowerInvariant()
    }
    $recipe = [ordered]@{
        format = 1
        difficulty = 'Lunatic-127'
        playerId = $PlayerId
        profile = $profileTag
        locale = $cfg.defaultLocale
        visualCommands = @($cfg.visualDialogCommands)
        gameVersion = (Get-Item -LiteralPath $exePath).VersionInfo.ProductVersion
        artifacts = $artifacts
    }
    [IO.File]::WriteAllText((Join-Path $workerDir 'bench-manifest.json'), ($recipe | ConvertTo-Json -Depth 5), [Text.UTF8Encoding]::new($false))
}

if ($BeforeStart) { & $BeforeStart $workerDir }

# 5. Launch headless, muted, BelowNormal isolated LBoL.exe
$unityLog = Join-Path $workerDir 'unity.log'
$preloader = Join-Path $bepDst 'core\BepInEx.Preloader.dll'
$bootCfg = Join-Path $workerDir 'boot.config'
$pluginFolder = if ($cfg -and $cfg.modPluginFolderName) { $cfg.modPluginFolderName } else { 'TargetModLocal' }
$modDllName = if ($cfg -and $cfg.modDllName) { $cfg.modDllName } else { 'TargetMod.dll' }
$expectedMod = Join-Path $bepDst "plugins\$pluginFolder\$modDllName"
$expectedSideloader = Join-Path $bepDst 'plugins\EntitySideloader\LBoL-Entity-Sideloader.dll'

$argStr = "-batchmode -nographics -nosound -screen-fullscreen 0 -screen-width 1280 -screen-height 720 -logFile `"$unityLog`" --doorstop-enabled true --doorstop-target-assembly `"$preloader`" --doorstop-boot-config-override `"$bootCfg`""

$psi = [System.Diagnostics.ProcessStartInfo]::new()
$psi.FileName = $exePath
$psi.Arguments = $argStr
$psi.WorkingDirectory = $rtFull
$psi.UseShellExecute = $false
$psi.CreateNoWindow = $true
$psi.WindowStyle = [System.Diagnostics.ProcessWindowStyle]::Hidden
$psi.Environment['LBOL_BENCH_APPROVED_ROOT'] = $swarmRoot
$psi.Environment['LBOL_BENCH_ISOLATED'] = '1'
$psi.Environment['LBOL_BENCH_OUTPUT'] = $outDir
$psi.Environment['LBOL_BENCH_SAVE_ROOT'] = $saveDir
$psi.Environment['LBOL_BENCH_FPS'] = if ($cfg -and $cfg.targetFps) { [string]$cfg.targetFps } else { '30' }
if ($cfg -and $cfg.visualDialogCommands -and $cfg.visualDialogCommands.Count -gt 0) {
    $psi.Environment['LBOL_BENCH_VISUAL_CMDS'] = ($cfg.visualDialogCommands -join ',')
}
if ($native) {
    $psi.Environment['LBOL_BENCH_PLAYER_ID'] = $PlayerId
    $psi.Environment['LBOL_BENCH_PROFILE'] = $profileTag
    $psi.Environment['LBOL_BENCH_CONTROLLER'] = $Controller
    $psi.Environment['LBOL_BENCH_HARNESS_TYPE'] = 'MoonTests.HuntAdventure'
    $psi.Environment['LBOL_BENCH_MOD_ID'] = 'LbolBench'
    $psi.Environment['LBOL_BENCH_MOD_VER'] = '1.0.0'
    $psi.Environment['KG_COACH_WAIT_SECONDS'] = '600'
}
# Legacy env var aliases for backward compatibility with existing smoke plugins
$psi.Environment['KG_SWARM_ISOLATED'] = '1'
$psi.Environment['KG_SWARM_OUTPUT'] = $outDir
$psi.Environment['KG_SWARM_SAVE_ROOT'] = $saveDir
$psi.Environment['TMP'] = $tmpDir
$psi.Environment['TEMP'] = $tmpDir
$psi.Environment['KAGEROU_TEST_OUTPUT'] = $outDir
$psi.Environment['KAGEROU_EXPECTED_MOD'] = $expectedMod
$psi.Environment['KAGEROU_EXPECTED_SIDELOADER'] = $expectedSideloader
$psi.Environment['KAGEROU_NO_CAPTURE'] = '1'
$psi.Environment['KG_TRACE_TEST'] = '1'
$psi.Environment['KG_L7_PLAN'] = $WorkerId
$psi.Environment['KG_L7_STRATEGY'] = 'Careful'
if ($Mode -eq 'coach') {
    $psi.Environment['KG_TABLE_MODE'] = 'coach'
    $psi.Environment['KG_TABLE_FIGHTS'] = [string]$Fights
} else {
    $null = $psi.Environment.Remove('KG_TABLE_MODE')
    $null = $psi.Environment.Remove('KG_TABLE_FIGHTS')
}

$proc = [System.Diagnostics.Process]::Start($psi)
if (!$proc) { throw "Failed to start $exePath" }
try { $proc.PriorityClass = [System.Diagnostics.ProcessPriorityClass]::BelowNormal } catch { }

$startUtc = ''
try { $startUtc = $proc.StartTime.ToUniversalTime().ToString('o') } catch { }

$rec = [ordered]@{
    workerId = $WorkerId
    pid = $proc.Id
    processStartUtc = $startUtc
    seed = $Seed
    kit = $Kit
    playerId = $PlayerId
    controller = $Controller
    mode = $Mode
    fights = $Fights
    exePath = $exePath
    workerDir = $workerDir
    freeRamGbBefore = [math]::Round($freeGB, 2)
    startedUtc = [DateTime]::UtcNow.ToString('o')
}
[IO.File]::WriteAllText((Join-Path $workerDir 'process.json'), ($rec | ConvertTo-Json -Depth 4), [Text.UTF8Encoding]::new($false))
Write-Output ("LAUNCHED {0} pid={1} seed={2} kit={3} mode={4} freeRamGB={5:N2}" -f $WorkerId, $proc.Id, $Seed, $Kit, $Mode, $freeGB)
