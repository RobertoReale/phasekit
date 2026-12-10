<#
    What arbiter*.tests.ps1 share: the helpers, a temporary root, and the fake claude.
    Dot-sourced by each of them, and by antigravity-readonly.tests.ps1, which puts the fake
    agy first on $fakeBin; not a test file itself.
#>
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot '..' 'lib' 'PhaseKit.ps1')
. (Join-Path $PSScriptRoot 'use-fakes.ps1')   # $fakeClaude, $fakeAgy: PK_FAKES picks the pwsh or the Python fakes

$fails = 0
function Test-Case($name, $got, $expected) {
    $ok = "$got" -eq "$expected"
    if (-not $ok) { $script:fails++ }
    $mark = if ($ok) { 'ok  ' } else { 'FAIL' }
    $colour = if ($ok) { 'Green' } else { 'Red' }
    Write-Host ("  {0}  {1,-60} -> {2} (expected {3})" -f $mark, $name, $got, $expected) -ForegroundColor $colour
}

$root = Join-Path ([IO.Path]::GetTempPath()) ('phasekit-arbiter-test-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $root -Force | Out-Null
$phasekit = Join-Path $PSScriptRoot '..' 'bin' 'phasekit.ps1'
$env:PHASEKIT_NO_LEGACY_NOTE = '1'  # as tools/run-tests.ps1 sets it: the same output run on its own
$fakeBin = $fakeClaude

function New-Project([string] $Name, [hashtable] $Settings) {
    $repo = Join-Path $root $Name
    New-Item -ItemType Directory -Path $repo -Force | Out-Null
    git -C $repo init -q -b main 2>$null
    git -C $repo config user.email 'test@example.invalid'
    git -C $repo config user.name 'test'
    Set-Content -LiteralPath (Join-Path $repo 'PLAN.md') -Value ("# Plan`n`n## 1. PHASE A - Only`n`n### A.1 - The only task`n`n" +
        "**Problem.** nothing yet`n`n**Done when.** good.txt exists`n`n## 2. Ledger`n`n- [ ] A.1 the only task`n")
    Set-Content -LiteralPath (Join-Path $repo 'PROMPTS.md') -Value "# Prompts`n`n## task`n`nDo {{TASK}}.`n"
    Set-Content -LiteralPath (Join-Path $repo '.gitignore') -Value "logs/`nfake/`nhome/`n"
    Set-Content -LiteralPath (Join-Path $repo 'good.txt') -Value 'good'
    $cfg = [ordered]@{
        plan = 'PLAN.md'; prompts = 'PROMPTS.md'; logDir = 'logs'; model = 'sonnet'; effort = 'medium'
        notify = $false; lessons = $false; handoff = $false
        gates = @(@{ name = 'good'; cwd = '.'; run = 'if (Test-Path good.txt) { $global:LASTEXITCODE = 0 } else { $global:LASTEXITCODE = 1 }' })
        autoSequence = @('A.1')
    }
    foreach ($k in $Settings.Keys) { $cfg[$k] = $Settings[$k] }
    $cfg | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath (Join-Path $repo 'phasekit.json')
    git -C $repo add -A 2>$null; git -C $repo commit -q -m 'start' 2>$null
    $fake = Join-Path $repo 'fake'
    New-Item -ItemType Directory -Path $fake -Force | Out-Null
    return [pscustomobject]@{ repo = $repo; fake = $fake }
}
function Invoke-Sequence($P, [hashtable] $Env) {
    $saved = @{}
    $vars = @{ PK_FAKE_DIR = $P.fake; PK_REVIEWS = ''; PK_FIX_AT = ''; PK_TAMPER = ''; PK_ASK = ''; PK_ASK_ON_FIX = ''; PK_ARBITER = ''
               PHASEKIT_HOME = (Join-Path $P.repo 'home'); PHASEKIT_CLAUDE_HOME = (Join-Path $P.repo 'home' 'accounts') }
    foreach ($k in $Env.Keys) { $vars[$k] = $Env[$k] }
    $vars['PATH'] = "$fakeBin$([IO.Path]::PathSeparator)$env:PATH"
    foreach ($k in $vars.Keys) { $saved[$k] = [Environment]::GetEnvironmentVariable($k); [Environment]::SetEnvironmentVariable($k, $vars[$k]) }
    try { $out = & pwsh -NoProfile -File $phasekit auto -Config (Join-Path $P.repo 'phasekit.json') 2>&1; $code = $LASTEXITCODE }
    finally { foreach ($k in $saved.Keys) { [Environment]::SetEnvironmentVariable($k, $saved[$k]) } }
    $read = { param($f) if (Test-Path $f) { Get-Content -LiteralPath $f -Raw } else { '' } }
    return [pscustomobject]@{
        code = $code; out = ($out -join "`n")
        calls = @((& $read (Join-Path $P.fake 'calls.txt')) -split "`r?`n" | Where-Object { $_ })
        prompts = (& $read (Join-Path $P.fake 'prompts.txt'))
        merged = [bool] (git -C $P.repo log main --oneline | Select-String 'Merge branch')
        stop = (& $read (Join-Path $P.repo 'logs' 'auto-stopped.txt'))
        decisions = (& $read (Join-Path $P.repo 'logs' 'decisions.md'))
        journal = (& $read (Join-Path $P.repo 'logs' 'auto-progress.log'))
    }
}
