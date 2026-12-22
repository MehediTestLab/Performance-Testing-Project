<#
.SYNOPSIS
  Starts the local self-hosted Node.js QuickPizza API on 127.0.0.1:8787 and runs Suite 3:
  1) Sudden 15x Spike & Recovery Test (10 -> 150 -> 10 VUs, server mode: normal)
  2) Open-Model Breakpoint / Capacity Discovery (ramping-arrival-rate 40 -> 380 RPS, server mode: capacity)
  3) Controlled Defect Detection Proof (25 VUs against injected DB slowdown + memory leak, server mode: defect)
  Captures live server telemetry (concurrency, 503 load-shedding, RSS/Heap memory) and stops cleanly.
#>
param(
    [int]$Port = 8787
)

$ErrorActionPreference = "Stop"

$ProjectRoot = Split-Path -Parent $PSScriptRoot
Set-Location $ProjectRoot

$env:Path = [System.Environment]::GetEnvironmentVariable("Path", "Machine") + ";" + [System.Environment]::GetEnvironmentVariable("Path", "User")
if (Test-Path "C:\Program Files\k6") {
    $env:Path = "C:\Program Files\k6;$env:Path"
}

$ResultsDir = Join-Path $ProjectRoot "results"
if (-not (Test-Path $ResultsDir)) {
    New-Item -ItemType Directory -Path $ResultsDir -Force | Out-Null
}

foreach ($f in @("k6_spike_summary.json", "k6_breakpoint_summary.json", "k6_defect_summary.json", "spike_breakpoint_meta.json")) {
    Remove-Item (Join-Path $ResultsDir $f) -ErrorAction SilentlyContinue
}

$k6Exe = (Get-Command k6).Source
$nodeExe = (Get-Command node).Source
$k6Ver = ((cmd /c "`"$k6Exe`" version 2>&1") | Out-String).Trim()
$nodeVer = ((cmd /c "`"$nodeExe`" -v 2>&1") | Out-String).Trim()

$BaseUrl = "http://127.0.0.1:$Port"
$ServerScript = Join-Path $ProjectRoot "local_target\server.js"

function Get-ServerMetrics {
    try {
        return Invoke-RestMethod -Uri "$BaseUrl/api/metrics" -Method Get -TimeoutSec 3
    } catch {
        return $null
    }
}

function Set-ServerMode {
    param([string]$Mode)
    $payload = @{ mode = $Mode; resetMetrics = $true } | ConvertTo-Json
    return Invoke-RestMethod -Uri "$BaseUrl/api/control/mode" -Method Post -ContentType "application/json" -Body $payload -TimeoutSec 3
}

function Invoke-MonitoredProfile {
    param(
        [string]$ProfileName,
        [int]$SampleIntervalMs = 3000
    )

    $env:PROFILE = $ProfileName
    $env:TARGET_URL = $BaseUrl

    $sw = [System.Diagnostics.Stopwatch]::StartNew()
    $proc = Start-Process -FilePath $k6Exe -ArgumentList @("run", "k6/local_spike_breakpoint.js") -NoNewWindow -PassThru
    $null = $proc.Handle

    $peakK6Bytes = 0L
    $samples = @()
    $lastSampleMs = -$SampleIntervalMs

    while (-not $proc.HasExited) {
        Start-Sleep -Milliseconds 350
        try {
            $procs = Get-Process -ErrorAction SilentlyContinue | Where-Object {
                $_.Id -eq $proc.Id -or $_.ProcessName -match "^k6$"
            }
            $totalWs = 0L
            foreach ($p in $procs) {
                $totalWs += [int64]$p.WorkingSet64
            }
            if ($totalWs -gt $peakK6Bytes) {
                $peakK6Bytes = $totalWs
            }
        } catch {
            # Ignore transient process read errors
        }

        $elapsedMs = [int]$sw.ElapsedMilliseconds
        if (($elapsedMs - $lastSampleMs) -ge $SampleIntervalMs) {
            $m = Get-ServerMetrics
            if ($null -ne $m) {
                $samples += [ordered]@{
                    elapsed_s          = [math]::Round($elapsedMs / 1000.0, 1)
                    mode               = $m.mode
                    total_requests     = $m.totalRequests
                    active_requests    = $m.activeRequests
                    peak_concurrency   = $m.peakConcurrency
                    capacity_503_count = $m.capacity503Count
                    leaked_objects     = $m.leakedObjects
                    rss_mb             = $m.rssMB
                    heap_used_mb       = $m.heapUsedMB
                    heap_total_mb      = $m.heapTotalMB
                }
            }
            $lastSampleMs = $elapsedMs
        }
    }

    $sw.Stop()
    $finalMetrics = Get-ServerMetrics
    if ($null -ne $finalMetrics) {
        $samples += [ordered]@{
            elapsed_s          = [math]::Round($sw.Elapsed.TotalSeconds, 1)
            mode               = $finalMetrics.mode
            total_requests     = $finalMetrics.totalRequests
            active_requests    = $finalMetrics.activeRequests
            peak_concurrency   = $finalMetrics.peakConcurrency
            capacity_503_count = $finalMetrics.capacity503Count
            leaked_objects     = $finalMetrics.leakedObjects
            rss_mb             = $finalMetrics.rssMB
            heap_used_mb       = $finalMetrics.heapUsedMB
            heap_total_mb      = $finalMetrics.heapTotalMB
        }
    }

    return [ordered]@{
        exit_code      = $proc.ExitCode
        wall_sec       = [math]::Round($sw.Elapsed.TotalSeconds, 2)
        k6_peak_ram_mb = [math]::Round($peakK6Bytes / 1MB, 1)
        server_final   = $finalMetrics
        server_samples = $samples
    }
}

Write-Host "Starting local self-hosted Node.js target on $BaseUrl ..." -ForegroundColor Cyan
$env:PORT = [string]$Port
$env:SERVER_MODE = "normal"
$serverProc = Start-Process -FilePath $nodeExe -ArgumentList @("`"$ServerScript`"") -NoNewWindow -PassThru

try {
    $ready = $false
    for ($i = 0; $i -lt 25; $i++) {
        Start-Sleep -Milliseconds 250
        try {
            $h = Invoke-RestMethod -Uri "$BaseUrl/health" -Method Get -TimeoutSec 2
            if ($h.status -eq "ok") {
                $ready = $true
                break
            }
        } catch {
            # Wait for startup
        }
    }
    if (-not $ready) {
        throw "Local Node.js target failed to become healthy at $BaseUrl/health"
    }
    Write-Host "Local target ready ($nodeVer)." -ForegroundColor Green

    # --- [1/3] Spike Test (mode: normal) ---
    $null = Set-ServerMode -Mode "normal"
    $spikeBaseline = Get-ServerMetrics
    Write-Host "=== [1/3] Running Spike & Recovery Test (10 -> 150 -> 10 VUs | mode=normal) ===" -ForegroundColor Cyan
    $spikeRun = Invoke-MonitoredProfile -ProfileName "spike" -SampleIntervalMs 3000
    Write-Host "Spike done | Exit=$($spikeRun.exit_code) | Wall=$($spikeRun.wall_sec)s | k6 PeakRAM=$($spikeRun.k6_peak_ram_mb) MB | PeakConc=$($spikeRun.server_final.peakConcurrency)" -ForegroundColor Green

    Start-Sleep -Seconds 4

    # --- [2/3] Open-Model Breakpoint / Capacity Discovery (mode: capacity) ---
    $null = Set-ServerMode -Mode "capacity"
    $bpBaseline = Get-ServerMetrics
    Write-Host "=== [2/3] Running Open-Model Breakpoint Capacity Test (40 -> 380 RPS | mode=capacity) ===" -ForegroundColor Cyan
    $bpRun = Invoke-MonitoredProfile -ProfileName "breakpoint" -SampleIntervalMs 3000
    Write-Host "Breakpoint done | Exit=$($bpRun.exit_code) | Wall=$($bpRun.wall_sec)s | PeakConc=$($bpRun.server_final.peakConcurrency) | Graceful503=$($bpRun.server_final.capacity503Count)" -ForegroundColor Green

    Start-Sleep -Seconds 4

    # --- [3/3] Controlled Fault Injection Proof (mode: defect) ---
    $null = Set-ServerMode -Mode "defect"
    $defectBaseline = Get-ServerMetrics
    Write-Host "=== [3/3] Running Controlled Fault-Injection Gate Proof (25 VUs | mode=defect) ===" -ForegroundColor Yellow
    $defectRun = Invoke-MonitoredProfile -ProfileName "defect" -SampleIntervalMs 3000
    Write-Host "Fault Injection done | Exit=$($defectRun.exit_code) (expected 99) | Heap=$($defectBaseline.heapUsedMB) -> $($defectRun.server_final.heapUsedMB) MB | Leaked=$($defectRun.server_final.leakedObjects)" -ForegroundColor Yellow

    # Restore clean normal mode before shutdown
    $null = Set-ServerMode -Mode "normal"

    $meta = [ordered]@{
        generated_at_utc    = (Get-Date).ToUniversalTime().ToString("yyyy-MM-dd HH:mm:ss 'UTC'")
        target_url          = $BaseUrl
        target_runtime      = "Node.js $nodeVer (local_target/server.js · 127.0.0.1 loopback)"
        k6_version          = $k6Ver
        os_version          = [System.Environment]::OSVersion.VersionString
        spike_baseline      = $spikeBaseline
        breakpoint_baseline = $bpBaseline
        defect_baseline     = $defectBaseline
        spike               = $spikeRun
        breakpoint          = $bpRun
        defect              = $defectRun
    }

    $metaPath = Join-Path $ResultsDir "spike_breakpoint_meta.json"
    $meta | ConvertTo-Json -Depth 6 | Set-Content -Path $metaPath -Encoding UTF8
    Write-Host "Saved Suite 3 telemetry to $metaPath" -ForegroundColor Cyan
} finally {
    if ($null -ne $serverProc -and -not $serverProc.HasExited) {
        Write-Host "Stopping local Node.js target (PID=$($serverProc.Id))..." -ForegroundColor DarkGray
        Stop-Process -Id $serverProc.Id -Force -ErrorAction SilentlyContinue
    }
}
