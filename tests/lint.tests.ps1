<#
    phasekit lint and phasekit draft. The lint is checked against a clean plan, against
    each mistake it exists to catch, against the things it must NOT flag (a plan's own
    numbered chapters, a plan in another language), and end to end: `phasekit auto`
    refuses a broken plan before any agent runs.

        pwsh -NoProfile -File tests/lint.tests.ps1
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

$root = Join-Path ([IO.Path]::GetTempPath()) ('phasekit-lint-test-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $root -Force | Out-Null
$phasekit = Join-Path $PSScriptRoot '..' 'bin' 'phasekit.ps1'
$env:PHASEKIT_NO_LEGACY_NOTE = '1'  # as tools/run-tests.ps1 sets it: the same output run on its own

$goodPlan = @'
# Plan

## 1. How this plan is run

### 1.1 The gates

Run the tests.

## 2. PHASE A — First

### A.1 — Do one thing

**Problem.** x

**Done when.** `pytest` passes.

### A.2 — Do another

**Problem.** y

**Done when.** the file exists.

## 9. Ledger

- [x] A.1 Do one thing
- [ ] A.2 Do another
'@
$fence = ([string] [char] 96) * 3
$prompts = "# Prompts`n`n## task`n`n$fence`nDo {{TASK}}.`n$fence`n"

function New-Plan([string] $Name, [string] $Plan, [hashtable] $Settings) {
    $dir = Join-Path $root $Name
    New-Item -ItemType Directory -Path $dir -Force | Out-Null
    Set-Content -LiteralPath (Join-Path $dir 'PLAN.md') -Value $Plan
    Set-Content -LiteralPath (Join-Path $dir 'PROMPTS.md') -Value $prompts
    $cfg = [ordered]@{ plan = 'PLAN.md'; prompts = 'PROMPTS.md'; logDir = 'logs'
        gates = @(@{ name = 'tests'; cwd = '.'; run = 'echo ok' }); autoSequence = @('A.1', 'A.2') }
    foreach ($k in $Settings.Keys) { $cfg[$k] = $Settings[$k] }
    $cfg | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath (Join-Path $dir 'phasekit.json')
    return (Get-PhaseKitConfig -Path (Join-Path $dir 'phasekit.json'))
}
function Get-Messages($cfg, [string] $level = 'error') { @(Test-PlanLint -Config $cfg | Where-Object level -eq $level | ForEach-Object { $_.message }) }

try {
    Write-Host 'a clean plan'

    $c = New-Plan 'clean' $goodPlan @{}
    Test-Case 'no findings at all' @(Test-PlanLint -Config $c).Count 0
    Test-Case 'a numbered chapter is not mistaken for a task' (@(Get-Messages $c) -join '') ''

    Write-Host 'the mistakes it exists to catch'

    $c = New-Plan 'no-section' ($goodPlan + "`n- [ ] A.3 A ghost") @{ autoSequence = @('A.1', 'A.2', 'A.3') }
    Test-Case 'a ledger row with no task section' (@(Get-Messages $c) -match 'A\.3 has no task section').Count 1

    $c = New-Plan 'no-row' ($goodPlan -replace '- \[ \] A\.2 Do another', '') @{ autoSequence = @('A.1') }
    Test-Case 'a task with no ledger row' (@(Get-Messages $c) -match 'task A\.2 has no ledger row').Count 1

    $c = New-Plan 'no-done' ($goodPlan -replace '\*\*Done when\.\*\* the file exists\.', 'Some prose.') @{}
    Test-Case 'a task with no Done when' (@(Get-Messages $c) -match "A\.2 has no 'Done when'").Count 1

    $c = New-Plan 'dup-row' ($goodPlan + "`n- [ ] A.2 Do another") @{}
    Test-Case 'a ledger row listed twice' (@(Get-Messages $c) -match 'A\.2 appears twice').Count 1

    $c = New-Plan 'unknown' $goodPlan @{ autoSequence = @('A.1', 'A.2', 'B.7') }
    Test-Case 'a sequence naming a target the plan lacks' (@(Get-Messages $c) -match 'names B\.7').Count 1

    $c = New-Plan 'twice' $goodPlan @{ autoSequence = @('A.1', 'A.2', 'A.2') }
    Test-Case 'a target listed twice in the sequence' (@(Get-Messages $c) -match 'lists A\.2 twice').Count 1

    $c = New-Plan 'unreached' $goodPlan @{ autoSequence = @('A.1') }
    Test-Case 'an unticked task the sequence never reaches' (@(Get-Messages $c) -match 'A\.2 is not done and autoSequence never reaches').Count 1
    Test-Case 'a ticked one is fine out of the sequence' (@(Get-Messages $c) -match 'A\.1 is not done').Count 0

    $c = New-Plan 'phase-target' $goodPlan @{ autoSequence = @('A') }
    Test-Case 'a phase target covers its tasks' @(Get-Messages $c).Count 0

    $c = New-Plan 'placeholder' $goodPlan @{ gates = @(@{ name = 'tests'; cwd = '.'; run = 'echo replace me' }) }
    Test-Case 'the template''s placeholder gate' (@(Get-Messages $c) -match 'placeholder').Count 1

    $c = New-Plan 'no-gates' $goodPlan @{ gates = @() }
    Test-Case 'no gates is a warning' (@(Get-Messages $c 'warning') -match 'no gates').Count 1
    $c = New-Plan 'gate-dir' $goodPlan @{ gates = @(@{ name = 'web'; cwd = 'frontend'; run = 'npm test' }) }
    Test-Case 'a gate directory not there yet is a warning, not an error' "$((@(Get-Messages $c 'warning') -match 'frontend').Count)/$(@(Get-Messages $c).Count)" '1/0'

    $c = New-Plan 'no-prompt' $goodPlan @{}
    Set-Content -LiteralPath $c.prompts -Value '# Prompts, none usable'
    Test-Case 'a target with no prompt block is a warning' (@(Get-Messages $c 'warning') -match 'no prompt block for A\.1').Count 1

    $c = New-Plan 'no-plan' $goodPlan @{}
    Remove-Item -LiteralPath $c.plan
    Test-Case 'a missing plan is an error' (@(Get-Messages $c) -match 'does not exist').Count 1

    Write-Host 'the same heading twice'

    # The chapter "### A.1" before the task "### A.1": every reader keeps the first.
    $c = New-Plan 'dup-heading' ($goodPlan -replace '### 1\.1 The gates', '### A.1 The gates') @{}
    $dup = @(Test-PlanLint -Config $c | Where-Object { $_.level -eq 'error' -and $_.message -match '### A\.1 is the heading of 2 sections' })
    Test-Case 'a duplicate ### heading is an error' $dup.Count 1
    Test-Case 'which names both lines' "$($dup[0].message -match 'lines 5, 11')/$($dup[0].where)" 'True/PLAN.md line 11'
    Test-Case 'a numbered chapter of its own number is not one' (@(Get-Messages (New-Plan 'dup-none' $goodPlan @{})) -match 'heading of').Count 0

    Write-Host 'references that do not exist'

    # A plan inside a git repository whose code has Get-Thing and src/lib.ps1, and not
    # Get-Missing or src/gone.ps1. The plan names all four, so the search must leave it out.
    $refPlan = $goodPlan -replace '\*\*Problem\.\*\* y', ("**Problem.** y, and ``Get-Prose`` before the label is not a reference.`n`n" +
        "**Change.** Reuse what is there. Reference: ``Get-Thing``, ``Get-Missing``,`n``src/lib.ps1``, ``src/gone.ps1``, ``src/*.ps1``.`n`n" +
        "Not in that paragraph: ``Get-Later``.`n`nWe talk about the label ``Reference:`` here: ``Get-Quoted``.`n`n" +
        "Reference, in the`nCLI: ``Get-Cli``.")
    function New-RefPlan([string] $Name, [string] $Plan, [hashtable] $Settings) {
        $cfg = New-Plan $Name $Plan $Settings
        $dir = $cfg.configDir
        New-Item -ItemType Directory -Path (Join-Path $dir 'src') -Force | Out-Null
        Set-Content -LiteralPath (Join-Path $dir 'src' 'lib.ps1') -Value "function Get-Thing { 'Get-ThingElse' }`n"
        git -C $dir init -q -b main 2>$null
        git -C $dir config user.email 'test@example.invalid'; git -C $dir config user.name 'test'
        git -C $dir add -A 2>$null; git -C $dir commit -q -m start 2>$null
        return $cfg
    }
    $c = New-RefPlan 'refs' $refPlan @{}
    $warn = @(Test-PlanLint -Config $c | Where-Object level -eq 'warning')
    $cited = @($warn | Where-Object { $_.message -match 'cites' } | ForEach-Object { $_.message -replace '^task \S+ cites (\S+),.*$', '$1' })
    Test-Case 'a name the code lacks warns' (@($cited) -contains '`Get-Missing`') 'True'
    Test-Case 'a path that does not exist warns' (@($cited) -contains 'src/gone.ps1') 'True'
    Test-Case 'a label with a qualifier across lines counts' (@($cited) -contains '`Get-Cli`') 'True'
    Test-Case 'nothing else: names, paths and globs that exist, prose, quoted labels' (@($cited) -join ' ') '`Get-Missing` src/gone.ps1 `Get-Cli`'
    Test-Case 'they are warnings, not errors' @(Get-Messages $c).Count 0
    $at = @($warn | Where-Object { $_.message -match 'Get-Missing' })[0].where -replace '^PLAN\.md line ', ''
    Test-Case 'on the line that cites it' ((Get-Content -LiteralPath $c.plan)[[int] $at - 1] -match 'Get-Missing') 'True'

    $c = New-RefPlan 'refs-label' ($refPlan -replace 'Reference: ', 'Riferimento: ') @{ planReferenceLabel = 'Riferimento:' }
    $cited = @(Get-Messages $c 'warning' | Where-Object { $_ -match 'cites' })
    Test-Case 'planReferenceLabel names the plan''s own label' "$((@($cited) -match 'Get-Missing').Count)/$((@($cited) -match 'Get-Cli').Count)" '1/0'
    $c = New-Plan 'refs-nogit' $refPlan @{}
    $w = @(Get-Messages $c 'warning')
    Test-Case 'outside a git repository: one warning, not a name per reference' "$((@($w) -match 'were not checked').Count)/$((@($w) -match 'Get-Missing').Count)" '1/0'
    $c = New-RefPlan 'refs-off' $refPlan @{ planReferenceLabel = '' }
    Test-Case 'and "" turns the check off' (@(Get-Messages $c 'warning') -match 'cites').Count 0

    Write-Host 'a plan in another language'

    $italian = $goodPlan -replace '\*\*Done when\.\*\*', '**Fatto quando.**'
    $c = New-Plan 'italian' $italian @{}
    Test-Case 'with the default label it is flagged' (@(Get-Messages $c) -match "no 'Done when'").Count 2
    $c = New-Plan 'italian-ok' $italian @{ planSections = @('Fatto quando') }
    Test-Case 'with its own label it checks out' @(Get-Messages $c).Count 0

    Write-Host 'the commands'

    $c = New-Plan 'cli-good' $goodPlan @{}
    $null = & pwsh -NoProfile -File $phasekit lint -Config (Join-Path $root 'cli-good' 'phasekit.json') 2>&1
    Test-Case 'phasekit lint exits 0 on a clean plan' $LASTEXITCODE 0
    $c = New-Plan 'cli-bad' ($goodPlan + "`n- [ ] A.3 A ghost") @{}
    $null = & pwsh -NoProfile -File $phasekit lint -Config (Join-Path $root 'cli-bad' 'phasekit.json') 2>&1
    Test-Case 'and 1 when there is an error' $LASTEXITCODE 1
    Set-Content -LiteralPath (Join-Path $root 'cli-bad' 'phasekit.json') -Value '{ "verify": "fats" }'
    $out = & pwsh -NoProfile -File $phasekit lint -Config (Join-Path $root 'cli-bad' 'phasekit.json') 2>&1
    Test-Case 'a broken phasekit.json is reported, not thrown' "$LASTEXITCODE/$([bool](($out -join ' ') -match 'verify'))" '1/True'

    # auto refuses a broken plan before any agent runs: the fake claude records every call.
    $repo = Join-Path $root 'auto-refuses'
    New-Item -ItemType Directory -Path $repo -Force | Out-Null
    git -C $repo init -q -b main 2>$null
    git -C $repo config user.email 'test@example.invalid'; git -C $repo config user.name 'test'
    Set-Content -LiteralPath (Join-Path $repo 'PLAN.md') -Value ($goodPlan + "`n- [ ] A.3 A ghost")
    Set-Content -LiteralPath (Join-Path $repo 'PROMPTS.md') -Value $prompts
    Set-Content -LiteralPath (Join-Path $repo '.gitignore') -Value "logs/`nfake/`nhome/`n"
    @{ plan = 'PLAN.md'; prompts = 'PROMPTS.md'; logDir = 'logs'; notify = $false
       gates = @(@{ name = 'tests'; cwd = '.'; run = 'echo ok' }); autoSequence = @('A.1', 'A.2', 'A.3') } |
        ConvertTo-Json -Depth 5 | Set-Content -LiteralPath (Join-Path $repo 'phasekit.json')
    git -C $repo add -A 2>$null; git -C $repo commit -q -m start 2>$null
    $fake = Join-Path $repo 'fake'; New-Item -ItemType Directory -Path $fake -Force | Out-Null
    $saved = @{ PATH = $env:PATH; PK_FAKE_DIR = $env:PK_FAKE_DIR; PHASEKIT_HOME = $env:PHASEKIT_HOME }
    $env:PATH = $fakeClaude + [IO.Path]::PathSeparator + $env:PATH
    $env:PK_FAKE_DIR = $fake; $env:PHASEKIT_HOME = Join-Path $repo 'home'
    try { $null = & pwsh -NoProfile -File $phasekit auto -Config (Join-Path $repo 'phasekit.json') 2>&1; $code = $LASTEXITCODE }
    finally { foreach ($k in $saved.Keys) { [Environment]::SetEnvironmentVariable($k, $saved[$k]) } }
    $stop = Join-Path $repo 'logs' 'auto-stopped.txt'
    Test-Case 'auto refuses a broken plan' $code 1
    Test-Case 'without calling any agent' (Test-Path (Join-Path $fake 'calls.txt')) 'False'
    Test-Case 'and the stop note says why' ((Get-Content -LiteralPath $stop -Raw) -match 'A\.3 has no task section') 'True'

    $out = & pwsh -NoProfile -File $phasekit draft -DryRun -Text 'una app per le note' 2>&1
    $text = $out -join "`n"
    Test-Case 'draft: the person''s words reach the prompt' ($text -match 'una app per le note') 'True'
    Test-Case 'draft: it talks in their language, writes in English' (($text -match 'language they write to you in') -and ($text -match 'Write every file in English')) 'True'
    Test-Case 'draft: it ends by linting what it wrote' ($text -match 'phasekit\.ps1" lint') 'True'
    Test-Case 'draft: the plan''s own placeholders survive' ($text -match '\{\{TASK\}\}') 'True'
}
finally {
    Remove-Item -LiteralPath $root -Recurse -Force -ErrorAction SilentlyContinue
}

Write-Host ''
if ($fails -gt 0) { Write-Host "$fails failing" -ForegroundColor Red; exit 1 }
Write-Host 'all green.' -ForegroundColor Green
