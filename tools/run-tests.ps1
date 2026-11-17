<#
.SYNOPSIS
  Runs every tests/*.tests.ps1, sorted by name, each in its own `pwsh -NoProfile` process.
.DESCRIPTION
  Prints "ok" or "FAIL" per file and a final summary; exits 1 if any file failed.
  Under GitHub Actions it wraps each file in ::group:: and reports failures with ::error::.
  This is the one place the loop lives: CI and the "pwsh suite" gate both call it.
#>
$ErrorActionPreference = 'Stop'

$root = Split-Path -Parent $PSScriptRoot
$inCI = [bool]$env:GITHUB_ACTIONS

$PSVersionTable.PSVersion | Out-String | Write-Host

$files = @(Get-ChildItem (Join-Path $root 'tests') -Filter '*.tests.ps1' | Sort-Object Name)
if (-not $files.Count) {
    Write-Host 'No test files found in tests/.'
    exit 1
}

$failed = @()
foreach ($t in $files) {
    if ($inCI) { Write-Host "::group::$($t.Name)" }
    & pwsh -NoProfile -File $t.FullName
    $code = $LASTEXITCODE
    if ($inCI) { Write-Host '::endgroup::' }
    if ($code -ne 0) {
        $failed += $t.Name
        if ($inCI) { Write-Host "::error::$($t.Name) failed (exit $code)" }
        Write-Host "FAIL  $($t.Name) (exit $code)"
    }
    else {
        Write-Host "ok    $($t.Name)"
    }
}

Write-Host ''
Write-Host "$($files.Count - $failed.Count) of $($files.Count) test files passed."
if ($failed.Count) {
    Write-Host "Failed: $($failed -join ', ')"
    exit 1
}
exit 0
