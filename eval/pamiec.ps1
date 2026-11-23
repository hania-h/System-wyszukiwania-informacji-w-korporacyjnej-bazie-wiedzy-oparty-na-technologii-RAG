<#
Pomiar pamięci usług (kontenery Dockera + Ollama uruchomiona w Windows).

Użycie (z folderu projektu):
  .\eval\pamiec.ps1 -Etykieta bezczynnosc -Sekundy 60
  .\eval\pamiec.ps1 -Etykieta indeksowanie -Sekundy 120     # w trakcie przetwarzania dokumentów
  .\eval\pamiec.ps1 -Etykieta odpowiadanie -Sekundy 60      # w trakcie zadawania pytań

Wyniki: eval\wyniki\pamiec.csv (każda próbka) i eval\wyniki\pamiec_podsumowanie.csv (średnie, MiB).
Jeśli PowerShell blokuje skrypt: powershell -ExecutionPolicy Bypass -File .\eval\pamiec.ps1 -Etykieta ...
#>
param(
    [Parameter(Mandatory = $true)][string]$Etykieta,
    [int]$Sekundy = 60,
    [int]$Odstep = 5
)

$inv = [System.Globalization.CultureInfo]::InvariantCulture
$utf8 = New-Object System.Text.UTF8Encoding($false)
$out = Join-Path $PSScriptRoot "wyniki"
New-Item -ItemType Directory -Force -Path $out | Out-Null
$samplesFile = Join-Path $out "pamiec.csv"
$summaryFile = Join-Path $out "pamiec_podsumowanie.csv"
$services = @("api", "worker-extract", "worker-embed", "db", "redis", "frontend", "ollama")

function To-MiB([string]$text) {
    if ($text -match '^\s*([\d\.]+)\s*([kKMGT]?i?B)') {
        $v = [double]::Parse($matches[1], $inv)
        switch ($matches[2]) {
            "B"   { return $v / 1MB }
            "KiB" { return $v / 1024 }
            "kB"  { return $v / 1024 }
            "MiB" { return $v }
            "MB"  { return $v }
            "GiB" { return $v * 1024 }
            "GB"  { return $v * 1024 }
            default { return $v }
        }
    }
    return 0
}

if (-not (Test-Path $samplesFile)) {
    [System.IO.File]::WriteAllText($samplesFile, "czas;etykieta;usluga;mib`n", $utf8)
}

$sums = @{}; $counts = @{}
foreach ($s in $services) { $sums[$s] = 0.0; $counts[$s] = 0 }

$end = (Get-Date).AddSeconds($Sekundy)
Write-Host "Pomiar '$Etykieta' przez $Sekundy s (co $Odstep s)..."
while ((Get-Date) -lt $end) {
    $now = (Get-Date).ToString("HH:mm:ss")
    $sample = @{}
    foreach ($line in (docker stats --no-stream --format "{{.Name}}|{{.MemUsage}}")) {
        $parts = $line -split '\|'
        if ($parts.Count -lt 2) { continue }
        foreach ($s in $services) {
            if ($parts[0] -match "-$([regex]::Escape($s))-\d+$") {
                if (-not $sample.ContainsKey($s)) { $sample[$s] = 0.0 }
                $sample[$s] += To-MiB (($parts[1] -split '/')[0])    # kilka replik = suma
            }
        }
    }
    # Ollama uruchomiona w Windows (gdy nie działa w kontenerze)
    if (-not $sample.ContainsKey("ollama")) {
        $procs = Get-Process | Where-Object { $_.ProcessName -like "ollama*" }
        if ($procs) { $sample["ollama"] = (($procs | Measure-Object WorkingSet64 -Sum).Sum) / 1MB }
    }
    $lines = ""
    foreach ($s in $sample.Keys) {
        $sums[$s] += $sample[$s]; $counts[$s] += 1
        $lines += "$now;$Etykieta;$s;" + $sample[$s].ToString("0.0", $inv) + "`n"
    }
    [System.IO.File]::AppendAllText($samplesFile, $lines, $utf8)
    Write-Host ("  {0}  " -f $now) ($sample.Keys | ForEach-Object { "{0}={1:0}MiB" -f $_, $sample[$_] })
    Start-Sleep -Seconds $Odstep
}

if (-not (Test-Path $summaryFile)) {
    [System.IO.File]::WriteAllText($summaryFile, "etykieta;" + (($services | ForEach-Object { $_ -replace '-', '_' }) -join ";") + "`n", $utf8)
}
$row = $Etykieta
foreach ($s in $services) {
    $avg = 0.0
    if ($counts[$s] -gt 0) { $avg = $sums[$s] / $counts[$s] }
    $row += ";" + $avg.ToString("0.0", $inv)
}
[System.IO.File]::AppendAllText($summaryFile, $row + "`n", $utf8)
Write-Host "Średnie dopisano do $summaryFile"
Write-Host $row
