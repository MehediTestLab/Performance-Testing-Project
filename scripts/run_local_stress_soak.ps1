<#
.SYNOPSIS
  Starts the local self-hosted Node.js QuickPizza API on 127.0.0.1:8787,
  runs Grafana k6 Stress Test (up to 100 VUs + recovery) and Soak Test (30 VUs sustained),
  captures server-side memory/concurrency telemetry, and cleanly stops the local server.
#>
param(
    [int]$Port = 8787,
    [int]$SoakSteadySec = 90
)

$ErrorActionPreference = "Stop"

$ProjectRoot = Split-Path -Parent $PSScriptRoot
Set-Location $ProjectRoot

# Refresh PATH so k6 and node are reliably discovered
$env:Path = [System.Environment]::GetEnvironmentVariable("Path", "Machine") + ";" + [System.Environment]::GetEnvironmentVariable("Path", "User")
if (Test-Path "C:\Program Files\k6") {
    $env:Path = "C:\Program Files\k6;$env:Path"
}

$ResultsDir = Join-Path $ProjectRoot "results"
if (-not (Test-Path $ResultsDir)) {
    New-Item -ItemType Directory -Path $ResultsDir -Force | Out-Null
}

# Clean previous local suite artifacts
Remove-Item (Join-Path $ResultsDir "k6_stress_summary.json") -ErrorAction SilentlyContinue
Remove-Item (Join-Path $ResultsDir "k6_soak_summary.json") -ErrorAction SilentlyContinue
Remove-Item (Join-Path $ResultsDir "local_suite_meta.json") -ErrorAction SilentlyContinue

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

function Invoke-MonitoredK6 {
    param(
        [string]$ProfileName,
        [int]$SampleIntervalMs = 5000
    )

    $env:PROFILE = $ProfileName
    $env:TARGET_URL = $BaseUrl
    $env:SOAK_STEADY_S = [string]$SoakSteadySec

    $sw = [System.Diagnostics.Stopwatch]::StartNew()
    $proc = Start-Process -FilePath $k6Exe -ArgumentList @("run", "k6/local_stress_soak.js") -NoNewWindow -PassThru
    $null = $proc.Handle

    $peakK6Bytes = 0L
    $samples = @()
    $lastSampleMs = -$SampleIntervalMs

    while (-not $proc.HasExited) {
        Start-Sleep -Milliseconds 400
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
            # Ignore transient process inspection errors
        }

        $elapsedMs = [int]$sw.ElapsedMilliseconds
        if (($elapsedMs - $lastSampleMs) -ge $SampleIntervalMs) {
            $m = Get-ServerMetrics
            if ($null -ne $m) {
                $samples += [ordered]@{
                    elapsed_s        = [math]::Round($elapsedMs / 1000.0, 1)
                    total_requests   = $m.totalRequests
                    active_requests  = $m.activeRequests
                    peak_concurrency = $m.peakConcurrency
                    rss_mb           = $m.rssMB
                    heap_used_mb     = $m.heapUsedMB
                    heap_total_mb    = $m.heapTotalMB
                }
            }
            $lastSampleMs = $elapsedMs
        }
    }

    $sw.Stop()
    $finalMetrics = Get-ServerMetrics
    if ($null -ne $finalMetrics) {
        $samples += [ordered]@{
            elapsed_s        = [math]::Round($sw.Elapsed.TotalSeconds, 1)
            total_requests   = $finalMetrics.totalRequests
            active_requests  = $finalMetrics.activeRequests
            peak_concurrency = $finalMetrics.peakConcurrency
            rss_mb           = $finalMetrics.rssMB
            heap_used_mb     = $finalMetrics.heapUsedMB
            heap_total_mb    = $finalMetrics.heapTotalMB
        }
    }

    return [ordered]@{
        exit_code        = $proc.ExitCode
        wall_sec         = [math]::Round($sw.Elapsed.TotalSeconds, 2)
        k6_peak_ram_mb   = [math]::Round($peakK6Bytes / 1MB, 1)
        server_final     = $finalMetrics
        server_samples   = $samples
    }
}

Write-Host "Starting local self-hosted Node.js target on $BaseUrl ..." -ForegroundColor Cyan
$env:PORT = [string]$Port
$serverProc = Start-Process -FilePath $nodeExe -ArgumentList @("`"$ServerScript`"") -NoNewWindow -PassThru

try {
    # Wait for /health readiness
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

    $baselineMetrics = Get-ServerMetrics

    Write-Host "=== [1/2] Running Grafana k6 Stepped Stress & Recovery Test (20 -> 50 -> 80 -> 100 -> 20 VUs) ===" -ForegroundColor Cyan
    $stressRun = Invoke-MonitoredK6 -ProfileName "stress" -SampleIntervalMs 5000
    Write-Host "Stress finished | Exit=$($stressRun.exit_code) | Wall=$($stressRun.wall_sec)s | k6 PeakRAM=$($stressRun.k6_peak_ram_mb) MB | Server PeakConcurrency=$($stressRun.server_final.peakConcurrency)" -ForegroundColor Green

    Write-Host "Cooling down 5 seconds and resetting server metrics before Soak Test..." -ForegroundColor Yellow
    Start-Sleep -Seconds 5
    $null = Invoke-RestMethod -Uri "$BaseUrl/api/metrics/reset" -Method Post -TimeoutSec 3
    $soakBaselineMetrics = Get-ServerMetrics

    Write-Host "=== [2/2] Running Grafana k6 Sustained Soak / Endurance Test (30 VUs x ${SoakSteadySec}s steady) ===" -ForegroundColor Cyan
    $soakRun = Invoke-MonitoredK6 -ProfileName "soak" -SampleIntervalMs 10000
    Write-Host "Soak finished | Exit=$($soakRun.exit_code) | Wall=$($soakRun.wall_sec)s | k6 PeakRAM=$($soakRun.k6_peak_ram_mb) MB | Server HeapEnd=$($soakRun.server_final.heapUsedMB) MB" -ForegroundColor Green

    $meta = [ordered]@{
        generated_at_utc    = (Get-Date).ToUniversalTime().ToString("yyyy-MM-dd HH:mm:ss 'UTC'")
        target_url          = $BaseUrl
        target_runtime      = "Node.js $nodeVer (local_target/server.js · 127.0.0.1 loopback)"
        k6_version          = $k6Ver
        os_version          = [System.Environment]::OSVersion.VersionString
        soak_steady_sec     = $SoakSteadySec
        baseline_metrics    = $baselineMetrics
        soak_baseline       = $soakBaselineMetrics
        stress              = $stressRun
        soak                = $soakRun
    }

    $metaPath = Join-Path $ResultsDir "local_suite_meta.json"
    $meta | ConvertTo-Json -Depth 6 | Set-Content -Path $metaPath -Encoding UTF8
    Write-Host "Saved local suite telemetry to $metaPath" -ForegroundColor Cyan

    if ($stressRun.exit_code -ne 0 -or $soakRun.exit_code -ne 0) {
        Write-Warning "One or both k6 profiles exited non-zero (stress=$($stressRun.exit_code), soak=$($soakRun.exit_code)). Check summary outputs."
    }
} finally {
    if ($null -ne $serverProc -and -not $serverProc.HasExited) {
        Write-Host "Stopping local Node.js target (PID=$($serverProc.Id))..." -ForegroundColor DarkGray
        Stop-Process -Id $serverProc.Id -Force -ErrorAction SilentlyContinue
    }
}
