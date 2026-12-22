<#
.SYNOPSIS
  Runs an identical 100-VU / 100-Thread Head-to-Head Resource & Performance Benchmark
  using Grafana k6 (Go) and Apache JMeter 5.6.3 (JVM) against the local self-hosted Node.js API
  on 127.0.0.1:8787. Captures live RAM (WorkingSet MB) & CPU (TotalProcessorTime s) time-series
  for both load generators plus server concurrency telemetry.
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
$JMeterBin = "C:\Tools\apache-jmeter-5.6.3\bin"
if (Test-Path $JMeterBin) {
    $env:Path = "$JMeterBin;$env:Path"
}

$ResultsDir = Join-Path $ProjectRoot "results"
if (-not (Test-Path $ResultsDir)) {
    New-Item -ItemType Directory -Path $ResultsDir -Force | Out-Null
}

foreach ($f in @("k6_100vu_summary.json", "jmeter_100vu_results.jtl", "jmeter_100vu.log", "head_to_head_meta.json")) {
    Remove-Item (Join-Path $ResultsDir $f) -ErrorAction SilentlyContinue
}

$k6Exe = (Get-Command k6).Source
$nodeExe = (Get-Command node).Source
$javaExe = (Get-Command java).Source
$jmeterJar = Join-Path $JMeterBin "ApacheJMeter.jar"

$k6Ver = ((cmd /c "`"$k6Exe`" version 2>&1") | Out-String).Trim()
$nodeVer = ((cmd /c "`"$nodeExe`" -v 2>&1") | Out-String).Trim()
$javaVer = ((cmd /c "`"$javaExe`" -version 2>&1") | Select-Object -First 1 | Out-String).Trim()
$jmeterVer = "Apache JMeter 5.6.3"
$logicalCores = [Environment]::ProcessorCount

$BaseUrl = "http://127.0.0.1:$Port"
$ServerScript = Join-Path $ProjectRoot "local_target\server.js"

function Get-ServerMetrics {
    try {
        return Invoke-RestMethod -Uri "$BaseUrl/api/metrics" -Method Get -TimeoutSec 3
    } catch {
        return $null
    }
}

function Invoke-MonitoredLoadGen {
    param(
        [string]$FilePath,
        [string[]]$ArgumentList,
        [int]$SampleIntervalMs = 2000
    )

    $sw = [System.Diagnostics.Stopwatch]::StartNew()
    $proc = Start-Process -FilePath $FilePath -ArgumentList $ArgumentList -NoNewWindow -PassThru
    $null = $proc.Handle

    $peakRamBytes = 0L
    $ramSamples = @()
    $maxCpuSec = 0.0
    $lastSampleMs = -$SampleIntervalMs
    $prevCpuSec = 0.0
    $prevWallSec = 0.0

    while (-not $proc.HasExited) {
        Start-Sleep -Milliseconds 300
        try {
            $p = Get-Process -Id $proc.Id -ErrorAction SilentlyContinue
            if ($null -ne $p) {
                $ws = [int64]$p.WorkingSet64
                if ($ws -gt $peakRamBytes) {
                    $peakRamBytes = $ws
                }
                $cpuNow = [double]$p.TotalProcessorTime.TotalSeconds
                if ($cpuNow -gt $maxCpuSec) {
                    $maxCpuSec = $cpuNow
                }

                $elapsedMs = [int]$sw.ElapsedMilliseconds
                if (($elapsedMs - $lastSampleMs) -ge $SampleIntervalMs) {
                    $wallNow = $elapsedMs / 1000.0
                    $dWall = [math]::Max(0.2, $wallNow - $prevWallSec)
                    $dCpu = [math]::Max(0.0, $cpuNow - $prevCpuSec)
                    $cpuUtilPct = [math]::Round(($dCpu / ($dWall * $logicalCores)) * 100.0, 1)
                    $srv = Get-ServerMetrics
                    $ramSamples += [PSCustomObject][ordered]@{
                        elapsed_s       = [math]::Round($wallNow, 1)
                        ram_mb          = [math]::Round($ws / 1MB, 1)
                        cpu_total_s     = [math]::Round($cpuNow, 2)
                        cpu_pct_host    = $cpuUtilPct
                        server_active   = if ($null -ne $srv) { $srv.activeRequests } else { 0 }
                    }
                    $prevCpuSec = $cpuNow
                    $prevWallSec = $wallNow
                    $lastSampleMs = $elapsedMs
                }
            }
        } catch {
            # Ignore transient process exit race
        }
    }

    $sw.Stop()
    try {
        $finalCpu = [double]$proc.TotalProcessorTime.TotalSeconds
        if ($finalCpu -gt $maxCpuSec) { $maxCpuSec = $finalCpu }
    } catch {}

    $avgRamMb = if ($ramSamples.Count -gt 0) {
        [math]::Round((($ramSamples | Measure-Object -Property ram_mb -Average).Average), 1)
    } else {
        [math]::Round($peakRamBytes / 1MB, 1)
    }

    $wallSec = [math]::Round($sw.Elapsed.TotalSeconds, 2)
    $avgCpuCores = if ($wallSec -gt 0) { [math]::Round($maxCpuSec / $wallSec, 2) } else { 0.0 }
    $avgCpuHostPct = if ($wallSec -gt 0) { [math]::Round(($maxCpuSec / ($wallSec * $logicalCores)) * 100.0, 1) } else { 0.0 }
    $serverFinal = Get-ServerMetrics

    return [ordered]@{
        exit_code        = $proc.ExitCode
        wall_sec         = $wallSec
        peak_ram_mb      = [math]::Round($peakRamBytes / 1MB, 1)
        avg_ram_mb       = $avgRamMb
        cpu_total_sec    = [math]::Round($maxCpuSec, 2)
        avg_cpu_cores    = $avgCpuCores
        avg_cpu_host_pct = $avgCpuHostPct
        samples          = $ramSamples
        server_final     = $serverFinal
    }
}

Write-Host "Starting local self-hosted Node.js target on $BaseUrl (mode=normal) ..." -ForegroundColor Cyan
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
        } catch {}
    }
    if (-not $ready) {
        throw "Local Node.js target failed to become healthy at $BaseUrl/health"
    }
    Write-Host "Local target ready ($nodeVer | Host Logical Cores: $logicalCores)." -ForegroundColor Green

    # --- [1/2] Grafana k6 (100 VUs, 10s ramp + 50s steady, 150ms think time) ---
    $null = Invoke-RestMethod -Uri "$BaseUrl/api/metrics/reset" -Method Post -TimeoutSec 3
    $env:TARGET_URL = $BaseUrl
    Write-Host "=== [1/2] Running Grafana k6 (Go Engine) — 100 VUs x 60s on $BaseUrl ===" -ForegroundColor Cyan
    $k6Run = Invoke-MonitoredLoadGen -FilePath $k6Exe -ArgumentList @("run", "k6/local_100vu_benchmark.js") -SampleIntervalMs 2000
    Write-Host "k6 done | Exit=$($k6Run.exit_code) | Wall=$($k6Run.wall_sec)s | PeakRAM=$($k6Run.peak_ram_mb) MB | AvgRAM=$($k6Run.avg_ram_mb) MB | CPU=$($k6Run.cpu_total_sec)s ($($k6Run.avg_cpu_host_pct)% host)" -ForegroundColor Green

    Write-Host "Cooling down 5 seconds and resetting server metrics before JMeter..." -ForegroundColor Yellow
    Start-Sleep -Seconds 5
    $null = Invoke-RestMethod -Uri "$BaseUrl/api/metrics/reset" -Method Post -TimeoutSec 3

    # --- [2/2] Apache JMeter 5.6.3 (100 Threads, 10s ramp + 50s steady, 150ms think time) ---
    Write-Host "=== [2/2] Running Apache JMeter 5.6.3 (JVM Engine) — 100 Threads x 60s on $BaseUrl ===" -ForegroundColor Cyan
    $jtlOut = Join-Path $ResultsDir "jmeter_100vu_results.jtl"
    $jlogOut = Join-Path $ResultsDir "jmeter_100vu.log"
    $jmxFile = Join-Path $ProjectRoot "jmeter\local_100vu_benchmark.jmx"
    $jmArgs = @(
        "-Xms256m", "-Xmx1024m",
        "-jar", "`"$jmeterJar`"",
        "-n", "-t", "`"$jmxFile`"",
        "-JtargetHost=127.0.0.1", "-JtargetPort=$Port",
        "-Jthreads=100", "-JrampUp=10", "-Jduration=60",
        "-l", "`"$jtlOut`"", "-j", "`"$jlogOut`""
    )
    $jmRun = Invoke-MonitoredLoadGen -FilePath $javaExe -ArgumentList $jmArgs -SampleIntervalMs 2000
    Write-Host "JMeter done | Exit=$($jmRun.exit_code) | Wall=$($jmRun.wall_sec)s | PeakRAM=$($jmRun.peak_ram_mb) MB | AvgRAM=$($jmRun.avg_ram_mb) MB | CPU=$($jmRun.cpu_total_sec)s ($($jmRun.avg_cpu_host_pct)% host)" -ForegroundColor Green

    $meta = [ordered]@{
        generated_at_utc = (Get-Date).ToUniversalTime().ToString("yyyy-MM-dd HH:mm:ss 'UTC'")
        target_url       = $BaseUrl
        target_runtime   = "Node.js $nodeVer (local_target/server.js · 127.0.0.1 loopback)"
        load_profile     = "Identical 100 VUs / Threads · 10s Ramp + 50s Steady (60s) · 150ms Think Time"
        logical_cores    = $logicalCores
        os_version       = [System.Environment]::OSVersion.VersionString
        k6               = [ordered]@{
            version          = $k6Ver
            exit_code        = $k6Run.exit_code
            wall_sec         = $k6Run.wall_sec
            peak_ram_mb      = $k6Run.peak_ram_mb
            avg_ram_mb       = $k6Run.avg_ram_mb
            cpu_total_sec    = $k6Run.cpu_total_sec
            avg_cpu_cores    = $k6Run.avg_cpu_cores
            avg_cpu_host_pct = $k6Run.avg_cpu_host_pct
            samples          = $k6Run.samples
            server_final     = $k6Run.server_final
        }
        jmeter           = [ordered]@{
            version          = $jmeterVer
            java_version     = $javaVer
            exit_code        = $jmRun.exit_code
            wall_sec         = $jmRun.wall_sec
            peak_ram_mb      = $jmRun.peak_ram_mb
            avg_ram_mb       = $jmRun.avg_ram_mb
            cpu_total_sec    = $jmRun.cpu_total_sec
            avg_cpu_cores    = $jmRun.avg_cpu_cores
            avg_cpu_host_pct = $jmRun.avg_cpu_host_pct
            samples          = $jmRun.samples
            server_final     = $jmRun.server_final
        }
    }

    $metaPath = Join-Path $ResultsDir "head_to_head_meta.json"
    $meta | ConvertTo-Json -Depth 6 | Set-Content -Path $metaPath -Encoding UTF8
    Write-Host "Saved 100-VU Head-to-Head telemetry to $metaPath" -ForegroundColor Cyan
} finally {
    if ($null -ne $serverProc -and -not $serverProc.HasExited) {
        Write-Host "Stopping local Node.js target (PID=$($serverProc.Id))..." -ForegroundColor DarkGray
        Stop-Process -Id $serverProc.Id -Force -ErrorAction SilentlyContinue
    }
}
