<#
    Invariant 1 as a check: the commands that check out branches, commit or merge refuse to
    run on the phasekit checkout they were loaded from, and run as usual from a separate
    clone driven by that same checkout. Dry runs and read-only commands still work on it.

    The "installation" is a temporary copy of this checkout's bin/ and lib/, made a git
    repository of its own, so the test never touches the checkout it runs from. Its one
    target is already done, so `auto` proceeds to the end without any agent being started.

        pwsh -NoProfile -File tests/installation.tests.ps1
#>
$ErrorActionPreference = 'Stop'

$fails = 0
function Test-Case($name, $got, $expected) {
    $ok = "$got" -eq "$expected"
    if (-not $ok) { $script:fails++ }
    $mark = if ($ok) { 'ok  ' } else { 'FAIL' }
    $colour = if ($ok) { 'Green' } else { 'Red' }
    Write-Host ("  {0}  {1,-62} -> {2} (expected {3})" -f $mark, $name, $got, $expected) -ForegroundColor $colour
}

# Runs a phasekit script in its own process from a directory, and returns the exit code and
# everything it printed.
function Invoke-PhaseKit([string] $Script, [string] $From, [string[]] $Arguments) {
    Push-Location -LiteralPath $From
    try {
        $out = @(& pwsh -NoProfile -File $Script @Arguments 2>&1 | ForEach-Object { [string] $_ })
        return [pscustomobject]@{ code = $LASTEXITCODE; text = ($out -join "`n") }
    } finally { Pop-Location }
}

$source = Split-Path -Parent $PSScriptRoot
$tmp = Join-Path ([IO.Path]::GetTempPath()) ('phasekit-installation-test-' + [guid]::NewGuid().ToString('N'))
$install = Join-Path $tmp 'phasekit'
$clone = Join-Path $tmp 'phasekit-dev'
$elsewhere = Join-Path $tmp 'elsewhere'
$stubs = Join-Path $tmp 'stubs'
$savedPath = $env:PATH

try {
    New-Item -ItemType Directory -Path $install, $elsewhere, $stubs -Force | Out-Null

    # Should the guard ever let a command through, it must not reach a real agent: these
    # stand-ins fail at once and spend nothing.
    foreach ($cli in @('claude', 'agy')) {
        if ($IsWindows) {
            Set-Content -LiteralPath (Join-Path $stubs "$cli.cmd") -Value '@exit /b 1'
        } else {
            $sh = Join-Path $stubs $cli
            Set-Content -LiteralPath $sh -Value "#!/bin/sh`nexit 1`n" -NoNewline
            & chmod +x $sh
        }
    }
    $env:PATH = $stubs + [IO.Path]::PathSeparator + $env:PATH

    foreach ($d in @('bin', 'lib', 'templates')) {
        Copy-Item -LiteralPath (Join-Path $source $d) -Destination (Join-Path $install $d) -Recurse
    }
    @'
{
  "plan": "PLAN.md",
  "prompts": "PROMPTS.md",
  "logDir": ".phasekit/logs",
  "mainBranch": "main",
  "branchPrefix": "plan/phase-",
  "notify": false,
  "review": false,
  "arbiter": false,
  "lintBeforeAuto": false,
  "gates": [],
  "autoSequence": ["1.1"]
}
'@ | Set-Content -LiteralPath (Join-Path $install 'phasekit.json')
    @'
# Plan

## Ledger

- [x] 1.1 Already done
'@ | Set-Content -LiteralPath (Join-Path $install 'PLAN.md')
    "# Prompts`n" | Set-Content -LiteralPath (Join-Path $install 'PROMPTS.md')
    ".phasekit/`n" | Set-Content -LiteralPath (Join-Path $install '.gitignore')

    git -C $install init -q -b main 2>&1 | Out-Null
    git -C $install config user.email 'test@example.invalid'
    git -C $install config user.name 'phasekit test'
    git -C $install config core.autocrlf false
    git -C $install add -A 2>&1 | Out-Null
    git -C $install commit -q -m 'the installation' 2>&1 | Out-Null
    git clone -q $install $clone 2>&1 | Out-Null

    $phasekit = Join-Path $install 'bin' 'phasekit.ps1'
    $env:PHASEKIT_NO_LEGACY_NOTE = '1'  # as tools/run-tests.ps1 sets it: the same output run on its own
    $headBefore = (git -C $install rev-parse HEAD).Trim()

    Write-Host 'auto on the installation itself, with its own bin/phasekit.ps1'
    $r = Invoke-PhaseKit $phasekit $install @('auto')
    Test-Case 'is refused (exit 1)' $r.code 1
    Test-Case 'says it is the installation' ($r.text -match 'refused: .+ is the phasekit installation') 'True'
    Test-Case 'names the separate-clone way' ($r.text -match '(?m)^\s+git clone .+ \.\./phasekit-dev$') 'True'
    Test-Case 'and how to drive the clone from here' ($r.text -match [regex]::Escape("bin$([IO.Path]::DirectorySeparatorChar)phasekit.ps1`" auto")) 'True'
    Test-Case 'nothing started: no journal, no log directory' (Test-Path (Join-Path $install '.phasekit')) 'False'
    Test-Case 'still on main' ((git -C $install branch --show-current).Trim()) 'main'
    Test-Case 'HEAD unchanged' ((git -C $install rev-parse HEAD).Trim()) $headBefore

    Write-Host 'the same from a separate clone, driven by the installation'
    $r = Invoke-PhaseKit $phasekit $clone @('auto')
    Test-Case 'proceeds (exit 0)' $r.code 0
    Test-Case 'not refused' ($r.text -match 'refused') 'False'
    Test-Case 'walks the sequence to the end' ($r.text -match 'Sequence complete') 'True'
    Test-Case 'the journal is in the clone' (Test-Path (Join-Path $clone '.phasekit' 'logs' 'auto-progress.log')) 'True'

    Write-Host 'the other commands that change the repository'
    foreach ($c in @('run', 'reply', 'continue', 'finish', 'merge')) {
        $r = Invoke-PhaseKit $phasekit $install @($c, '1.1')
        Test-Case "$c is refused" "$($r.code) $($r.text -match "phasekit $c refused")" '1 True'
    }
    $r = Invoke-PhaseKit $phasekit $install @('auto', '-Detach', '-NoFollow')
    Test-Case 'auto -Detach is refused here, before detaching' "$($r.code) $($r.text -match 'refused') $($r.text -match 'Detached')" '1 True False'
    $r = Invoke-PhaseKit $phasekit $elsewhere @('auto', '-Config', (Join-Path $install 'phasekit.json'))
    Test-Case 'auto -Config pointing at it from elsewhere is refused' $r.code 1
    Test-Case 'merge -DryRun is still refused (merge has no dry run)' (Invoke-PhaseKit $phasekit $install @('merge', '1.1', '-DryRun')).code 1

    Write-Host 'what still works on the installation'
    $r = Invoke-PhaseKit $phasekit $install @('auto', '-DryRun')
    Test-Case 'auto -DryRun' "$($r.code) $($r.text -match 'refused')" '0 False'
    $r = Invoke-PhaseKit $phasekit $install @('run', '1.1', '-DryRun')
    Test-Case 'run -DryRun' "$($r.code) $($r.text -match 'refused')" '0 False'
    foreach ($c in @('status', 'steps', 'models', 'version')) {
        $r = Invoke-PhaseKit $phasekit $install @($c)
        Test-Case "$c" "$($r.code) $($r.text -match 'refused')" '0 False'
    }
    # Their exit codes speak about this stand-in plan (lint finds it thin, check finds no
    # branch), not about the guard: what matters here is that they ran.
    foreach ($c in @(@('check', '1.1'), @('dashboard'), @('lint'), @('forecast'), @('spend'), @('logs'))) {
        $r = Invoke-PhaseKit $phasekit $install $c
        Test-Case "$($c[0]) is not refused" ($r.text -match 'refused') 'False'
    }
    Test-Case 'still on main after all of it' ((git -C $install branch --show-current).Trim()) 'main'
    Test-Case 'HEAD still unchanged' ((git -C $install rev-parse HEAD).Trim()) $headBefore
}
finally {
    $env:PATH = $savedPath
    Set-Location $source
    Remove-Item -LiteralPath $tmp -Recurse -Force -ErrorAction SilentlyContinue
}

Write-Host ''
if ($fails) { Write-Host "$fails failing case(s)." -ForegroundColor Red; exit 1 }
Write-Host 'all green.' -ForegroundColor Green
exit 0
