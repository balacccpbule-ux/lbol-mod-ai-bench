#Requires -Version 7.0
[CmdletBinding()]
param(
    [switch]$ListPlayers,
    [string]$PlayerId,
    [ValidateSet('A','B')][string]$Kit = 'A',
    [ValidateRange(0,2147483647)][int]$Seed = 270000,
    [ValidateSet('Rules','PPO','Desk')][string]$Driver = 'Rules',
    [string]$Weights,
    [int]$PolicySeed = 42,
    [switch]$Evaluate,
    [switch]$Refresh,
    [string]$ConfigPath = (Join-Path (Split-Path $PSScriptRoot -Parent) 'config.json')
)
$ErrorActionPreference = 'Stop'
$repo = Split-Path $PSScriptRoot -Parent
if (!(Test-Path -LiteralPath $ConfigPath -PathType Leaf)) {
    throw 'Copy config.example.json to config.json and fill in local game, BepInEx and output paths.'
}
$ConfigPath = (Resolve-Path -LiteralPath $ConfigPath).Path
$cfg = Get-Content -LiteralPath $ConfigPath -Raw -Encoding utf8 | ConvertFrom-Json
if ($cfg.smokePluginDll) { throw 'play.ps1 uses NativeAdventure. Leave smokePluginDll empty.' }
if (Get-Process -Name LBoL -ErrorAction SilentlyContinue) { throw 'Wait for the current game to exit first.' }
if (!$PlayerId) { $PlayerId = $cfg.playerId }
if ($Evaluate -and $Driver -ne 'PPO') { throw '-Evaluate requires -Driver PPO.' }
$Kit = $Kit.ToUpperInvariant()
$controller = if ($ListPlayers) { 'List' } elseif ($Driver -eq 'Rules') { 'Rules' } else { 'Desk' }
$id = 'Native_' + [guid]::NewGuid().ToString('N').Substring(0,12)
$worker = Join-Path $cfg.runsRoot $id
$stamp = Join-Path $cfg.runtimeRoot 'bench-setup.sha256'
$signature = (Get-FileHash -Algorithm SHA256 -LiteralPath $ConfigPath).Hash
if ($Refresh -or !(Test-Path -LiteralPath $stamp) -or (Get-Content -LiteralPath $stamp -Raw).Trim() -ne $signature) {
    & (Join-Path $PSScriptRoot 'build_native.ps1') -ConfigPath $ConfigPath
    & (Join-Path $PSScriptRoot 'setup_isolated_runtime.ps1') -ConfigPath $ConfigPath
    Set-Content -LiteralPath $stamp -Value $signature -Encoding ascii
}
$preflight = $null
if (!$ListPlayers -and $Driver -eq 'PPO') {
    if (!$Weights) {
        $safeId = $PlayerId -replace '[^a-zA-Z0-9_-]', '_'
        $Weights = Join-Path $cfg.runsRoot "models/$safeId-$Kit.npz"
    }
    if ($Evaluate -and !(Test-Path -LiteralPath $Weights)) { throw 'Evaluation requires trained weights.' }
    $train = @((Join-Path $repo 'python/native_ppo.py'), $worker, '--weights', $Weights, '--seed', $PolicySeed)
    if ($Evaluate) { $train += '--eval' }
    $preflight = {
        & python @train --check-only
        if (!$?) { throw "PPO preflight failed. The game was not started." }
    }.GetNewClosure()
}
Write-Output "WORKER_DIR=$worker"
& (Join-Path $PSScriptRoot 'launch_worker.ps1') -WorkerId $id -Seed $Seed -Kit $Kit -ConfigPath $ConfigPath -Controller $controller -PlayerId $PlayerId -BeforeStart $preflight
$processInfo = Get-Content -LiteralPath (Join-Path $worker 'process.json') -Raw -Encoding utf8 | ConvertFrom-Json
if (!$ListPlayers -and $Driver -eq 'Desk') {
    Write-Output "Answer with python/desk_step.py --worker-dir $worker"
    return
}
if (!$ListPlayers -and $Driver -eq 'PPO') {
    & python @train
    if ($LASTEXITCODE) { throw "PPO failed. Inspect $worker/out/runtime-result.txt and unity.log." }
}
$game = Get-Process -Id $processInfo.pid -ErrorAction SilentlyContinue
if ($game -and !$game.WaitForExit(900000)) { throw "Worker timeout. Inspect $worker/unity.log" }
$resultFile = Join-Path $worker 'out/runtime-result.txt'
if (!(Test-Path -LiteralPath $resultFile)) { throw "No native terminal. Inspect $worker/unity.log and BepInEx/LogOutput.log" }
$result = Get-Content -LiteralPath $resultFile -Raw -Encoding utf8
if (!$result.StartsWith('PASS:')) { throw $result }
$run = Join-Path $worker "out/runs/$id"
if ($ListPlayers) {
    Import-Csv -Delimiter "`t" -LiteralPath (Join-Path $run 'players.tsv') | Format-Table -AutoSize
} else {
    $summary = (Get-Content -LiteralPath (Join-Path $run 'progress.tsv') -Raw).Trim().Split("`t")
    if ($summary.Length -ne 10 -or $summary[4] -notin 'TrueEnd','NormalEnd','Failure') { throw "Incomplete terminal in $run" }
    Write-Output ("RESULT player={0} kit={1} seed={2} status={3} act={4} floor={5} battles={6} hp={7}" -f $PlayerId,$Kit,$Seed,$summary[4],$summary[2],$summary[3],$summary[6],$summary[9])
}
