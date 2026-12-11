<#
    What models*.tests.ps1 share: the helpers, a temporary root, and the fake claude and agy
    first on PATH. Dot-sourced by each of them; not a test file itself.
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
    Write-Host ("  {0}  {1,-62} -> {2,-8} (expected {3})" -f $mark, $name, $got, $expected) -ForegroundColor $colour
}

$root = Join-Path ([IO.Path]::GetTempPath()) ('phasekit-models-test-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $root -Force | Out-Null
$phasekit = Join-Path $PSScriptRoot '..' 'bin' 'phasekit.ps1'
$env:PHASEKIT_NO_LEGACY_NOTE = '1'  # as tools/run-tests.ps1 sets it: the same output run on its own
$sep = [IO.Path]::PathSeparator
$savedPath = $env:PATH
$env:PATH = $fakeAgy + $sep + $fakeClaude + $sep + $env:PATH

$hardSection = "### A.1 - Reconcile the tracker`n`n**Problem.** A race condition between restore and discard breaks an invariant and loses data.`n`n**Done when.** the test passes."
$mechSection = "### A.1 - Refresh the README`n`n**Problem.** The README documentation and the screenshots are out of date.`n`n**Done when.** the README shows the new commands."
$plainSection = "### A.1 - Add a setting`n`n**Problem.** Users want to choose the interval.`n`n**Done when.** the setting is stored and read."

function New-Config([string] $Section, [hashtable] $Settings) {
    $dir = Join-Path $root ([guid]::NewGuid().ToString('N').Substring(0, 8))
    New-Item -ItemType Directory -Path $dir -Force | Out-Null
    Set-Content -LiteralPath (Join-Path $dir 'PLAN.md') -Value ("# Plan`n`n## 1. PHASE A - Only`n`n$Section`n`n## 2. Ledger`n`n- [ ] A.1 the task`n")
    Set-Content -LiteralPath (Join-Path $dir 'PROMPTS.md') -Value "## task`n"
    $cfg = [ordered]@{ plan = 'PLAN.md'; prompts = 'PROMPTS.md'; logDir = 'logs'; model = 'opus'; effort = 'medium'; gates = @(); autoSequence = @('A.1') }
    foreach ($k in $Settings.Keys) { $cfg[$k] = $Settings[$k] }
    $cfg | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath (Join-Path $dir 'phasekit.json')
    return (Get-PhaseKitConfig -Path (Join-Path $dir 'phasekit.json'))
}
function Get-Pick($c) { $p = Resolve-TargetModel -Config $c -Item @(Get-AutoSequence -Config $c)[0]; return "$($p.model)/$($p.effort)" }

function New-Project([string] $Name, [hashtable] $Settings, [string] $Section = $plainSection, [switch] $Good) {
    $repo = Join-Path $root $Name
    New-Item -ItemType Directory -Path $repo -Force | Out-Null
    git -C $repo init -q -b main 2>$null
    git -C $repo config user.email 'test@example.invalid'; git -C $repo config user.name 'test'
    Set-Content -LiteralPath (Join-Path $repo 'PLAN.md') -Value ("# Plan`n`n## 1. PHASE A - Only`n`n$Section`n`n## 2. Ledger`n`n- [ ] A.1 the only task`n")
    Set-Content -LiteralPath (Join-Path $repo 'PROMPTS.md') -Value "# Prompts`n`n## task`n`nDo {{TASK}}.`n"
    Set-Content -LiteralPath (Join-Path $repo '.gitignore') -Value "logs/`nfake/`nhome/`n"
    Set-Content -LiteralPath (Join-Path $repo 'CLAUDE.md') -Value '# Project rules'
    if ($Good) { Set-Content -LiteralPath (Join-Path $repo 'good.txt') -Value 'good' }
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
    # The accounts are the test's own (none, unless it makes some), never the machine's.
    $vars = @{ PK_FAKE_DIR = $P.fake; PK_REVIEWS = ''; PK_AGY_REVIEWS = ''; PK_FIX_AT = ''; PK_AGY_LIMIT = ''; PK_CLAUDE_LIMIT = ''
               PK_CLAUDE_LIMIT_ACCOUNTS = ''; PK_CLAUDE_AUTH_ACCOUNTS = ''; PK_CLAUDE_LIMIT_KINDS = ''; PK_CLAUDE_LOGGED_OUT = ''; PK_AGY_MODELS = ''
               PK_CLAUDE_LIMIT_MODELS = ''; PK_CLAUDE_LIMIT_LOGINS = ''; PK_AGY_AUTH = ''; PK_AGY_AUTH_SECONDS = ''; PK_AGY_RESET = ''; PHASEKIT_HOME = (Join-Path $P.repo 'home')
               PHASEKIT_CLAUDE_HOME = (Join-Path $P.repo 'home' 'accounts'); CLAUDE_CONFIG_DIR = '' }
    foreach ($k in $Env.Keys) { $vars[$k] = $Env[$k] }
    $saved = @{}
    foreach ($k in $vars.Keys) { $saved[$k] = [Environment]::GetEnvironmentVariable($k); [Environment]::SetEnvironmentVariable($k, $vars[$k]) }
    try { $out = & pwsh -NoProfile -File $phasekit auto -Config (Join-Path $P.repo 'phasekit.json') 2>&1; $code = $LASTEXITCODE }
    finally { foreach ($k in $saved.Keys) { [Environment]::SetEnvironmentVariable($k, $saved[$k]) } }
    $read = { param($f) $p = Join-Path $P.fake $f; if (Test-Path $p) { Get-Content -LiteralPath $p -Raw } else { '' } }
    $journal = Join-Path $P.repo 'logs' 'auto-progress.log'
    return [pscustomobject]@{
        code = $code; out = ($out -join "`n")
        calls = @((& $read 'calls.txt') -split "`r?`n" | Where-Object { $_ })
        prompts = (& $read 'prompts.txt')
        merged = [bool] (git -C $P.repo log main --oneline | Select-String 'Merge branch')
        journal = $(if (Test-Path $journal) { Get-Content -LiteralPath $journal -Raw } else { '' })
        accounts = @((& $read 'accounts.txt') -split "`r?`n" | Where-Object { $_ })
        limits = $(if (Test-Path (Join-Path $P.repo 'home' 'account-limits.json')) { Get-Content -LiteralPath (Join-Path $P.repo 'home' 'account-limits.json') -Raw } else { '' })
    }
}
function Add-Accounts($P) {
    # Two signed-in Claude accounts on the test's "machine": main and b.
    foreach ($n in @('.claude', '.claude-b')) {
        $d = Join-Path $P.repo 'home' 'accounts' $n
        New-Item -ItemType Directory -Path $d -Force | Out-Null
        Set-Content -LiteralPath (Join-Path $d '.credentials.json') -Value '{}'
    }
}
