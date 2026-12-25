param(
    [Parameter(Mandatory)][string]$PlanFile,
    [Parameter(Mandatory)][string]$RunsRoot,
    [string]$Label = 'Wave',
    [string]$RuntimeRoot = '',
    [int]$StaggerSeconds = 8,
    [double]$MinFreeRamGB = 3.5,
    [string]$Mode = 'coach',
    [int]$Fights = 999
)
$ErrorActionPreference = 'Stop'

if (!(Test-Path -LiteralPath $PlanFile)) { throw "Missing PlanFile: $PlanFile" }
$plan = Get-Content -LiteralPath $PlanFile -Raw -Encoding UTF8 | ConvertFrom-Json
$launchScript = Join-Path $PSScriptRoot 'launch_worker.ps1'
$readyFile = Join-Path $RunsRoot "supervisor_ready_$Label.json"
$telemetryFile = Join-Path $RunsRoot "supervisor_telemetry_$Label.jsonl"

New-Item -ItemType Directory -Path $RunsRoot -Force | Out-Null
if (Test-Path -LiteralPath $readyFile) { Remove-Item -LiteralPath $readyFile -Force }
if (Test-Path -LiteralPath $telemetryFile) { Remove-Item -LiteralPath $telemetryFile -Force }

$pids = @()
$launchedIds = @()
foreach ($w in $plan) {
    $d = Join-Path $RunsRoot $w.id
    if (Test-Path -LiteralPath $d) { Remove-Item -LiteralPath $d -Recurse -Force }
    $argsList = @(
        '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', $launchScript,
        '-WorkerId', $w.id, '-Seed', [string]$w.seed, '-Kit', $w.kit,
        '-Mode', $Mode, '-Fights', [string]$Fights,
        '-MinFreeRamGB', [string]$MinFreeRamGB, '-RunsRoot', $RunsRoot
    )
    if ($RuntimeRoot) { $argsList += @('-RuntimeRoot', $RuntimeRoot) }
    & powershell @argsList
    if ($LASTEXITCODE -ne 0) {
        Write-Warning "STOPPING_LAUNCH_AT $($w.id) exit=$LASTEXITCODE"
        break
    }
    $pinfo = Get-Content -LiteralPath (Join-Path $d 'process.json') -Raw -Encoding UTF8 | ConvertFrom-Json
    $pids += [int]$pinfo.pid
    $launchedIds += $w.id
    if ($launchedIds.Count -lt $plan.Count) { Start-Sleep -Seconds $StaggerSeconds }
}

$os = Get-CimInstance Win32_OperatingSystem
$readyObj = [ordered]@{
    label = $Label
    launched = $launchedIds.Count
    workerIds = $launchedIds
    pids = $pids
    freeRamGbAfterLaunch = [math]::Round($os.FreePhysicalMemory / 1MB, 2)
    readyUtc = [DateTime]::UtcNow.ToString('o')
}
[IO.File]::WriteAllText($readyFile, ($readyObj | ConvertTo-Json -Depth 4), [Text.UTF8Encoding]::new($false))
Write-Output ("SUPERVISOR_READY label={0} count={1} freeRamGB={2:N2}" -f $Label, $launchedIds.Count, $readyObj.freeRamGbAfterLaunch)

while ($true) {
    $alive = @()
    $totalWsMB = 0.0
    foreach ($pidVal in $pids) {
        $p = Get-Process -Id $pidVal -ErrorAction SilentlyContinue
        if ($p) {
            $alive += $pidVal
            $totalWsMB += ($p.WorkingSet64 / 1MB)
        }
    }
    $osNow = Get-CimInstance Win32_OperatingSystem
    $snap = [ordered]@{
        utc = [DateTime]::UtcNow.ToString('o')
        aliveCount = $alive.Count
        totalWsMB = [math]::Round($totalWsMB, 1)
        freeRamGB = [math]::Round($osNow.FreePhysicalMemory / 1MB, 2)
    }
    [IO.File]::AppendAllText($telemetryFile, (($snap | ConvertTo-Json -Compress) + "`n"), [Text.UTF8Encoding]::new($false))
    if ($alive.Count -eq 0) {
        Write-Output "SUPERVISOR_ALL_EXITED"
        break
    }
    Start-Sleep -Seconds 10
}
