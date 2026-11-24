<#
.SYNOPSIS
  Runs every tests/*.tests.ps1, each in its own `pwsh -NoProfile` process, several at a time.
.DESCRIPTION
  By default the files run concurrently (ForEach-Object -Parallel), -Jobs at a time. Each
  file's output is captured and printed as one block when that file finishes, so the output
  of different files never interleaves. The slowest files start first: the duration of each
  file is kept in .phasekit/test-times.json (git-ignored) and the next run sorts by it,
  longest first; files with no record yet start before the others, largest first.

  -Serial keeps the old behaviour: one file at a time, sorted by name, output streamed live.

  Prints "ok" or "FAIL" per file, then a summary with each file's duration and the total wall
  time; exits 1 if any file failed. Under GitHub Actions each file's block is wrapped in
  ::group:: and a failure is reported with ::error::. This is the one place the loop lives:
  CI and the "pwsh suite" gate both call it.
.PARAMETER Jobs
  How many files run at once. Default: the number of processors, capped at 8.
.PARAMETER Serial
  Run the files one at a time, sorted by name, streaming their output.
#>
param(
    [ValidateRange(1, 64)]
    [int] $Jobs = [Math]::Min([Environment]::ProcessorCount, 8),
    [switch] $Serial
)
$ErrorActionPreference = 'Stop'

$root = Split-Path -Parent $PSScriptRoot
$inCI = [bool]$env:GITHUB_ACTIONS
# The one-line legacy note bin/phasekit.ps1 prints to stderr since 2.0.0 is no part of what the
# files check, so it is hidden for all of them; tests/version.tests.ps1 clears this to check it.
$env:PHASEKIT_NO_LEGACY_NOTE = '1'
$timesFile = Join-Path $root '.phasekit' 'test-times.json'

$PSVersionTable.PSVersion | Out-String | Write-Host

$files = @(Get-ChildItem (Join-Path $root 'tests') -Filter '*.tests.ps1' | Sort-Object Name)
if (-not $files.Count) {
    Write-Host 'No test files found in tests/.'
    exit 1
}

# The last measured duration of each file, by name. A missing or unreadable record only
# costs the ordering, never the run.
$times = @{}
if (Test-Path -LiteralPath $timesFile) {
    try {
        $json = Get-Content -LiteralPath $timesFile -Raw | ConvertFrom-Json
        foreach ($p in $json.PSObject.Properties) { $times[$p.Name] = [double]$p.Value }
    }
    catch { Write-Host "(ignoring unreadable $timesFile)" }
}

# Formats with a decimal point on every machine: -f would follow the locale ("1,7 s").
function Format-Text([string] $Format) {
    [string]::Format([Globalization.CultureInfo]::InvariantCulture, $Format, [object[]]$args)
}

function Write-FileVerdict($r) {
    if ($r.Code -ne 0) {
        if ($inCI) { Write-Host "::error::$($r.Name) failed (exit $($r.Code))" }
        Write-Host (Format-Text 'FAIL  {0} (exit {1}, {2:F1} s)' $r.Name $r.Code $r.Seconds)
    }
    else {
        Write-Host (Format-Text 'ok    {0} ({1:F1} s)' $r.Name $r.Seconds)
    }
}

$wall = [Diagnostics.Stopwatch]::StartNew()
$results = [Collections.Generic.List[object]]::new()

if ($Serial) {
    foreach ($t in $files) {
        if ($inCI) { Write-Host "::group::$($t.Name)" }
        $sw = [Diagnostics.Stopwatch]::StartNew()
        & pwsh -NoProfile -File $t.FullName
        $code = $LASTEXITCODE
        $sw.Stop()
        if ($inCI) { Write-Host '::endgroup::' }
        $r = [pscustomobject]@{ Name = $t.Name; Code = $code; Seconds = $sw.Elapsed.TotalSeconds }
        $results.Add($r)
        Write-FileVerdict $r
    }
}
else {
    # Longest first, so the slowest file is not the last one to start. Files with no record
    # (new ones, or the first run) go first, largest first: size is the only hint there is.
    $known = @($files | Where-Object { $times.ContainsKey($_.Name) } |
            Sort-Object @{ Expression = { $times[$_.Name] }; Descending = $true }, Name)
    $unknown = @($files | Where-Object { -not $times.ContainsKey($_.Name) } |
            Sort-Object @{ Expression = 'Length'; Descending = $true }, Name)
    $ordered = @($unknown) + @($known)

    Write-Host "Running $($files.Count) test files, $Jobs at a time."
    Write-Host ''

    $ordered | ForEach-Object -ThrottleLimit $Jobs -Parallel {
        # A fresh runspace: nothing of the caller's is here. 'Continue', so a line on stderr
        # is captured like any other instead of stopping the file.
        $ErrorActionPreference = 'Continue'
        $t = $_
        $sw = [Diagnostics.Stopwatch]::StartNew()
        $out = @(& pwsh -NoProfile -File $t.FullName 2>&1 | ForEach-Object { "$_" })
        $code = $LASTEXITCODE
        $sw.Stop()
        [pscustomobject]@{ Name = $t.Name; Code = $code; Seconds = $sw.Elapsed.TotalSeconds; Output = $out }
    } | ForEach-Object {
        # This block runs in the calling runspace, one finished file at a time.
        if ($inCI) { Write-Host "::group::$($_.Name)" }
        else { Write-Host "=== $($_.Name)" }
        foreach ($line in $_.Output) { Write-Host $line }
        if ($inCI) { Write-Host '::endgroup::' }
        $results.Add($_)
        Write-FileVerdict $_
        Write-Host ''
    }
}
$wall.Stop()

# Record this run's durations for the next run's ordering; keep the records of files that
# did not run this time (a renamed file's old record is harmless).
foreach ($r in $results) { $times[$r.Name] = [Math]::Round($r.Seconds, 1) }
try {
    $dir = Split-Path -Parent $timesFile
    if (-not (Test-Path -LiteralPath $dir)) { New-Item -ItemType Directory -Path $dir -Force | Out-Null }
    $ordered = [ordered]@{}
    foreach ($k in ($times.Keys | Sort-Object)) { $ordered[$k] = $times[$k] }
    $ordered | ConvertTo-Json | Set-Content -LiteralPath $timesFile -Encoding utf8
}
catch { Write-Host "(could not write $timesFile`: $($_.Exception.Message))" }

$failed = @($results | Where-Object { $_.Code -ne 0 } | ForEach-Object Name)
# A file that left no result at all did not pass either.
$ran = @($results | ForEach-Object Name)
$failed += @($files | Where-Object { $_.Name -notin $ran } | ForEach-Object { "$($_.Name) (no result)" })
$mode = if ($Serial) { 'serially' } else { "$Jobs at a time" }

Write-Host ''
Write-Host 'Duration of each file, longest first:'
foreach ($r in ($results | Sort-Object Seconds -Descending)) {
    $mark = if ($r.Code -ne 0) { 'FAIL' } else { 'ok  ' }
    Write-Host (Format-Text '  {0}  {1,7:F1} s  {2}' $mark $r.Seconds $r.Name)
}
Write-Host ''
Write-Host "$($files.Count - $failed.Count) of $($files.Count) test files passed."
Write-Host (Format-Text 'Wall time: {0:F1} s ({1}).' $wall.Elapsed.TotalSeconds $mode)
if ($failed.Count) {
    Write-Host "Failed: $($failed -join ', ')"
    exit 1
}
exit 0
