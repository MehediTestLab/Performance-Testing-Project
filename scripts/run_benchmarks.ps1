<#
.SYNOPSIS
  Runs identical ultra-safe performance benchmarks against Grafana QuickPizza
  using both Grafana k6 and Apache JMeter, capturing execution time and peak RAM.
#>
$ErrorActionPreference = "Stop"

$ProjectRoot = Split-Path -Parent $PSScriptRoot
Set-Location $ProjectRoot

# Refresh PATH so newly installed k6 and OpenJDK 17 are immediately available
$env:Path = [System.Environment]::GetEnvironmentVariable("Path", "Machine") + ";" + [System.Environment]::GetEnvironmentVariable("Path", "User")
$JMeterBin = "C:\Tools\apache-jmeter-5.6.3\bin"
if (Test-Path $JMeterBin) {
    $env:Path = "$JMeterBin;$env:Path"
}

$ResultsDir = Join-Path $ProjectRoot "results"
if (-not (Test-Path $ResultsDir)) {
    New-Item -ItemType Directory -Path $ResultsDir -Force | Out-Null
}

# Clean previous run artifacts
Remove-Item (Join-Path $ResultsDir "k6_summary.json") -ErrorAction SilentlyContinue
Remove-Item (Join-Path $ResultsDir "jmeter_results.jtl") -ErrorAction SilentlyContinue
Remove-Item (Join-Path $ResultsDir "jmeter.log") -ErrorAction SilentlyContinue
Remove-Item (Join-Path $ResultsDir "run_meta.json") -ErrorAction SilentlyContinue

$k6Exe = (Get-Command k6).Source
$jmeterBat = Join-Path $JMeterBin "jmeter.bat"
$javaExe = (Get-Command java).Source

$k6Ver = ((cmd /c "`"$k6Exe`" version 2>&1") | Out-String).Trim()
$javaVer = ((cmd /c "`"$javaExe`" -version 2>&1") | Select-Object -First 1 | Out-String).Trim()
$jmeterVer = "Apache JMeter 5.6.3"

function Invoke-MonitoredProcess {
    param(
        [string]$FilePath,
        [string[]]$ArgumentList,
        [string]$ProcessNamePattern
    )
    $sw = [System.Diagnostics.Stopwatch]::StartNew()
    $proc = Start-Process -FilePath $FilePath -ArgumentList $ArgumentList -NoNewWindow -PassThru
    $null = $proc.Handle
    $peakBytes = 0L

    while (-not $proc.HasExited) {
        Start-Sleep -Milliseconds 350
        try {
            $totalWs = 0L
            $procs = Get-Process -ErrorAction SilentlyContinue | Where-Object {
                $_.Id -eq $proc.Id -or ($ProcessNamePattern -and $_.ProcessName -match $ProcessNamePattern)
            }
            foreach ($p in $procs) {
                $totalWs += [int64]$p.WorkingSet64
            }
            if ($totalWs -gt $peakBytes) {
                $peakBytes = $totalWs
            }
        } catch {
            # Ignore transient process inspection errors
        }
    }
    $sw.Stop()
    return @{
        ExitCode   = $proc.ExitCode
        DurationS  = [math]::Round($sw.Elapsed.TotalSeconds, 2)
        PeakRamMB  = [math]::Round($peakBytes / 1MB, 1)
    }
}

Write-Host "=== [1/2] Running Grafana k6 Ultra-Safe Benchmark (Max 5 VUs, 2.5s think time) ===" -ForegroundColor Cyan
$k6Run = Invoke-MonitoredProcess -FilePath $k6Exe -ArgumentList @("run", "k6/quickpizza_benchmark.js") -ProcessNamePattern "^k6$"
Write-Host "k6 finished | Exit=$($k6Run.ExitCode) | Wall=$($k6Run.DurationS)s | PeakRAM=$($k6Run.PeakRamMB) MB" -ForegroundColor Green

# Polite 5-second cooldown before starting JMeter against shared public sandbox
Write-Host "Cooling down 5 seconds before JMeter run..." -ForegroundColor Yellow
Start-Sleep -Seconds 5

Write-Host "=== [2/2] Running Apache JMeter Ultra-Safe Benchmark (Max 5 Threads, 2.5s think time) ===" -ForegroundColor Cyan
$jtlOut = Join-Path $ResultsDir "jmeter_results.jtl"
$jlogOut = Join-Path $ResultsDir "jmeter.log"
$jmxFile = Join-Path $ProjectRoot "jmeter\quickpizza_benchmark.jmx"
$jmeterJar = Join-Path $JMeterBin "ApacheJMeter.jar"

$jmRun = Invoke-MonitoredProcess -FilePath $javaExe -ArgumentList @("-Xms256m", "-Xmx512m", "-jar", "`"$jmeterJar`"", "-n", "-t", "`"$jmxFile`"", "-l", "`"$jtlOut`"", "-j", "`"$jlogOut`"") -ProcessNamePattern "^java$"
Write-Host "JMeter finished | Exit=$($jmRun.ExitCode) | Wall=$($jmRun.DurationS)s | PeakRAM=$($jmRun.PeakRamMB) MB" -ForegroundColor Green

$meta = [ordered]@{
    generated_at_utc = (Get-Date).ToUniversalTime().ToString("yyyy-MM-dd HH:mm:ss 'UTC'")
    target_url       = "https://quickpizza.grafana.com"
    load_profile     = "Ultra-Safe (Max 5 VUs · 70% below polite sandbox limit · 2.5s think time)"
    os_version       = [System.Environment]::OSVersion.VersionString
    k6               = [ordered]@{
        version     = $k6Ver
        exit_code   = $k6Run.ExitCode
        wall_sec    = $k6Run.DurationS
        peak_ram_mb = $k6Run.PeakRamMB
    }
    jmeter           = [ordered]@{
        version      = $jmeterVer
        java_version = $javaVer
        exit_code    = $jmRun.ExitCode
        wall_sec     = $jmRun.DurationS
        peak_ram_mb  = $jmRun.PeakRamMB
    }
}

$metaPath = Join-Path $ResultsDir "run_meta.json"
$meta | ConvertTo-Json -Depth 5 | Set-Content -Path $metaPath -Encoding UTF8
Write-Host "Saved run metadata to $metaPath" -ForegroundColor Cyan

if ($k6Run.ExitCode -ne 0 -or $jmRun.ExitCode -ne 0) {
    Write-Warning "One or both tools returned a non-zero exit code (k6=$($k6Run.ExitCode), jmeter=$($jmRun.ExitCode)). Check summary outputs."
}
