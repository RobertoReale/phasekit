<#
    Gates by path (PLAN.md 1.17): a gate with "paths" is skipped on a task branch when no file
    the branch changed falls under them, and runs when one does, in each of git's four states
    (committed, staged, unstaged, untracked). Every gate runs on the main branch, without
    -ByPath (what `phasekit gates -All` asks for), with PHASEKIT_FULL_GATES=1, and when git
    cannot name the changed files. A gate with no paths always runs.

        pwsh -NoProfile -File tests/gate-paths.tests.ps1
#>
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot '..' 'lib' 'PhaseKit.ps1')

$fails = 0
function Test-Case($name, $got, $expected) {
    $ok = "$got" -eq "$expected"
    if (-not $ok) { $script:fails++ }
    $mark = if ($ok) { 'ok  ' } else { 'FAIL' }
    $colour = if ($ok) { 'Green' } else { 'Red' }
    Write-Host ("  {0}  {1,-62} -> {2,-12} (expected {3})" -f $mark, $name, $got, $expected) -ForegroundColor $colour
}

function Test-Glob([string[]] $Paths, [string] $File) { return (Test-GatePathsChanged -Paths $Paths -Files @($File)) }

Write-Host 'the globs'

Test-Case 'a folder with a slash is everything under it' (Test-Glob 'bin/' 'bin/phasekit.ps1') 'True'
Test-Case 'however deep' (Test-Glob 'bin/' 'bin/a/b/c.ps1') 'True'
Test-Case 'but not a folder whose name starts the same' (Test-Glob 'bin/' 'binary/x') 'False'
Test-Case 'a plain name is that file' (Test-Glob 'phasekit.json' 'phasekit.json') 'True'
Test-Case 'at the root only' (Test-Glob 'phasekit.json' 'templates/phasekit.json') 'False'
Test-Case '* stays inside a folder' (Test-Glob '*.md' 'README.md') 'True'
Test-Case 'and does not cross one' (Test-Glob '*.md' 'docs/a.md') 'False'
Test-Case '**/ crosses any number of folders' (Test-Glob '**/*.md' 'docs/x/a.md') 'True'
Test-Case 'or none' (Test-Glob '**/*.md' 'README.md') 'True'
Test-Case 'in the middle as well' (Test-Glob 'src/**/x.py' 'src/x.py') 'True'
Test-Case 'a trailing ** is everything under' (Test-Glob 'src/**' 'src/a/b.py') 'True'
Test-Case '? is one character' (Test-Glob 'a?.txt' 'ab.txt') 'True'
Test-Case 'never a slash' (Test-Glob 'a?b' 'a/b') 'False'
Test-Case 'every other character is itself' (Test-Glob 'a+b.txt' 'aab.txt') 'False'
Test-Case 'and matches itself' (Test-Glob 'a+b (1).txt' 'a+b (1).txt') 'True'
Test-Case 'letter case aside' (Test-Glob 'Docs/' 'docs/A.md') 'True'
Test-Case 'a backslash is a slash' (Test-Glob 'lib\' 'lib/PhaseKit.ps1') 'True'
Test-Case 'a leading ./ is dropped' (Test-Glob './lib/' 'lib/x') 'True'
Test-Case 'and so is a leading /' (Test-Glob '/lib/' 'lib/x') 'True'
Test-Case '! takes a file back out' (Test-Glob @('tests/', '!tests/contract/') 'tests/contract/test_a.py') 'False'
Test-Case 'and leaves the rest in' (Test-Glob @('tests/', '!tests/contract/') 'tests/fakes/claude.py') 'True'
Test-Case 'the last glob that matches decides' (Test-Glob @('docs/', '!docs/', 'docs/api/') 'docs/api/x.md') 'True'
Test-Case 'only ! globs: every other file counts' (Test-Glob @('!docs/') 'src/a.py') 'True'
Test-Case 'and theirs do not' (Test-Glob @('!docs/') 'docs/a.md') 'False'
Test-Case 'globs that name nothing: as no paths at all' (Test-Glob @('', '  ', '!', './') 'x') 'True'
Test-Case 'one changed file of many is enough' (Test-GatePathsChanged -Paths 'docs/' -Files @('a.txt', 'docs/b.md')) 'True'
Test-Case 'no changed file, nothing under them' (Test-GatePathsChanged -Paths 'docs/' -Files @()) 'False'

Write-Host 'what a gate lists'

Test-Case 'no paths' @(Get-GatePaths -Gate ([pscustomobject]@{ name = 'a'; run = 'x' })).Count 0
Test-Case 'an empty list is none' @(Get-GatePaths -Gate ([pscustomobject]@{ name = 'a'; paths = @() })).Count 0
Test-Case 'one string is one glob' (@(Get-GatePaths -Gate ([pscustomobject]@{ name = 'a'; paths = 'src/' })) -join ',') 'src/'
Test-Case 'blank entries are left out' (@(Get-GatePaths -Gate ([pscustomobject]@{ name = 'a'; paths = @('src/', '', ' ') })) -join ',') 'src/'

$root = Join-Path ([IO.Path]::GetTempPath()) ('phasekit-gatepaths-test-' + [guid]::NewGuid().ToString('N'))
$repo = Join-Path $root 'repo'
$logs = Join-Path $root 'logs'
$ran = Join-Path $root 'ran.txt'
New-Item -ItemType Directory -Path $repo, $logs -Force | Out-Null
$savedFull = $env:PHASEKIT_FULL_GATES
$savedHome = $env:PHASEKIT_HOME

function Set-File([string] $Path, [string] $Text) {
    $full = Join-Path $repo $Path
    New-Item -ItemType Directory -Path (Split-Path -Parent $full) -Force | Out-Null
    Set-Content -LiteralPath $full -Value $Text
}

function New-TaskBranch {
    # A fresh task branch off main with a clean tree, so each case starts from nothing changed.
    git -C $repo checkout -q -f main 2>$null
    git -C $repo clean -fdq 2>$null
    git -C $repo checkout -q -B 'plan/phase-A.1' 2>$null
}

function Get-Ran {
    # The gates that ran since the last call, in order, comma-separated.
    if (-not (Test-Path -LiteralPath $ran)) { return '' }
    $names = @(Get-Content -LiteralPath $ran)
    Remove-Item -LiteralPath $ran -Force
    return ($names -join ',')
}

function Invoke-Case([switch] $ByPath) {
    $out = @(Invoke-Gates -Config $cfg -ByPath:$ByPath 6>&1)
    $script:failed = @($out | Where-Object { $_ -is [int] })[-1]
    $script:lines = @($out | Where-Object { $_ -isnot [int] } | ForEach-Object { "$_" })
    return Get-Ran
}

try {
    $env:PHASEKIT_FULL_GATES = $null
    git -C $repo init -q -b main 2>$null
    git -C $repo config user.email 'test@example.invalid'
    git -C $repo config user.name 'test'
    git -C $repo config commit.gpgsign false
    git -C $repo config core.autocrlf false
    Set-File 'docs/guide.md' 'guide'
    Set-File 'src/app.txt' 'app'
    git -C $repo add -A; git -C $repo commit -q -m 'start' 2>$null

    $docs = [pscustomobject]@{ name = 'docs'; run = "Add-Content -LiteralPath '$ran' -Value docs"; paths = @('docs/') }
    $always = [pscustomobject]@{ name = 'always'; run = "Add-Content -LiteralPath '$ran' -Value always" }
    $cfg = [pscustomobject]@{ codeDir = $repo; configDir = $repo; workingDir = $repo; logDir = $logs
        gates = @($docs, $always) }
    $skipLine = '  SKIP  ' + 'docs'.PadRight(22) + ' (nothing changed under its paths)'

    Write-Host 'on a task branch'

    Test-Case 'on main every gate runs' (Invoke-Case -ByPath) 'docs,always'
    New-TaskBranch
    Test-Case 'a branch that changed nothing skips the gate' (Invoke-Case -ByPath) 'always'
    Test-Case 'and says so on its line' ($lines -contains $skipLine) 'True'
    Test-Case 'a skipped gate is no failure' $failed 0
    Set-File 'src/app.txt' 'changed'
    git -C $repo add -A; git -C $repo commit -q -m 'outside' 2>$null
    Test-Case 'a change outside its paths skips it' (Invoke-Case -ByPath) 'always'

    New-TaskBranch
    Set-File 'docs/new.md' 'new'
    git -C $repo add -A; git -C $repo commit -q -m 'inside' 2>$null
    Test-Case 'a committed change under its paths runs it' (Invoke-Case -ByPath) 'docs,always'
    Test-Case 'with no SKIP line' (@($lines | Where-Object { $_.StartsWith('  SKIP') }).Count) 0

    New-TaskBranch
    Set-File 'docs/new.md' 'new'
    git -C $repo add -A
    Test-Case 'a staged one runs it' (Invoke-Case -ByPath) 'docs,always'

    New-TaskBranch
    Set-File 'docs/guide.md' 'edited'
    Test-Case 'an unstaged one runs it' (Invoke-Case -ByPath) 'docs,always'

    New-TaskBranch
    Set-File 'docs/new.md' 'new'
    Test-Case 'an untracked one runs it' (Invoke-Case -ByPath) 'docs,always'

    New-TaskBranch
    git -C $repo mv docs/guide.md guide.md
    git -C $repo commit -q -m 'moved out' 2>$null
    Test-Case 'a file moved out of its paths runs it' (Invoke-Case -ByPath) 'docs,always'

    New-TaskBranch
    git -C $repo rm -q docs/guide.md
    git -C $repo commit -q -m 'deleted' 2>$null
    Test-Case 'a deleted one runs it' (Invoke-Case -ByPath) 'docs,always'

    Write-Host 'when every gate runs'

    New-TaskBranch
    Test-Case 'without -ByPath (gates -All)' (Invoke-Case) 'docs,always'
    $env:PHASEKIT_FULL_GATES = '1'
    Test-Case 'with PHASEKIT_FULL_GATES=1' (Invoke-Case -ByPath) 'docs,always'
    $env:PHASEKIT_FULL_GATES = '0'
    Test-Case 'any other value of it is not asking' (Invoke-Case -ByPath) 'always'
    $env:PHASEKIT_FULL_GATES = $null

    $cfg | Add-Member -NotePropertyName mainBranch -NotePropertyValue 'no-such-branch'
    Test-Case 'git cannot find the base' (Invoke-Case -ByPath) 'docs,always'
    $cfg.PSObject.Properties.Remove('mainBranch')

    git -C $repo checkout -q --detach 2>$null
    Test-Case 'a detached HEAD is not a task branch' (Invoke-Case -ByPath) 'docs,always'

    $cfg.codeDir = $root
    Test-Case 'outside a git repository' (Invoke-Case -ByPath) 'docs,always'
    $cfg.codeDir = $repo

    Write-Host 'the command: phasekit gates and -All'

    $phasekit = Join-Path $PSScriptRoot '..' 'bin' 'phasekit.ps1'
    $env:PHASEKIT_NO_LEGACY_NOTE = '1'  # as tools/run-tests.ps1 sets it: the same output run on its own
    $env:PHASEKIT_HOME = Join-Path $root 'home'
    git -C $repo checkout -q -f main 2>$null
    [ordered]@{ plan = 'PLAN.md'; prompts = 'PROMPTS.md'; logDir = '.phasekit/logs'; gates = @($docs, $always) } |
        ConvertTo-Json -Depth 6 | Set-Content -LiteralPath (Join-Path $repo 'phasekit.json')
    Set-File '.gitignore' '.phasekit/'
    git -C $repo add -A; git -C $repo commit -q -m 'config' 2>$null
    New-TaskBranch
    Push-Location $repo
    try {
        $out = @(& pwsh -NoProfile -File $phasekit gates 2>&1 | ForEach-Object { "$_" })
        Test-Case 'phasekit gates skips it on a task branch' (Get-Ran) 'always'
        Test-Case 'and prints the SKIP line' ($out -contains $skipLine) 'True'
        Test-Case 'and calls that green' ($out -contains 'All gates green.') 'True'
        $out = @(& pwsh -NoProfile -File $phasekit gates -All 2>&1 | ForEach-Object { "$_" })
        Test-Case 'phasekit gates -All runs it' (Get-Ran) 'docs,always'
        Test-Case 'with no SKIP line' (@($out | Where-Object { $_.StartsWith('  SKIP') }).Count) 0
    }
    finally { Pop-Location }

    Write-Host 'this repository: tools/gate-select.ps1 -Gate pwsh-suite applies the gate''s paths'

    # For a phasekit older than 1.17, which ignores "paths": the rule is the paths of the
    # "pwsh suite" gate in the phasekit.json of the repository it checks.
    $select = Join-Path $PSScriptRoot '..' 'tools' 'gate-select.ps1'
    git -C $repo checkout -q -f main 2>$null
    $suiteGate = [ordered]@{ name = 'pwsh suite'; cwd = '.'; run = 'echo suite'
        paths = @('bin/', 'lib/', 'tools/', 'tests/', '!tests/contract/', 'phasekit.json') }
    [ordered]@{ plan = 'PLAN.md'; prompts = 'PROMPTS.md'; logDir = '.phasekit/logs'; gates = @($suiteGate) } |
        ConvertTo-Json -Depth 6 | Set-Content -LiteralPath (Join-Path $repo 'phasekit.json')
    git -C $repo add -A; git -C $repo commit -q -m 'suite config' 2>$null
    function Get-Selected([string] $Changed) {
        New-TaskBranch
        if ($Changed) { Set-File $Changed 'x' }
        return ((& pwsh -NoProfile -File $select -Gate pwsh-suite -Root $repo -DryRun 2>&1) -join ' ')
    }
    Test-Case 'nothing changed: skipped' ((Get-Selected '') -match '^pwsh suite skipped') 'True'
    Test-Case 'a doc changed: skipped' ((Get-Selected 'docs/other.md') -match '^pwsh suite skipped') 'True'
    Test-Case 'a contract test changed: skipped' ((Get-Selected 'tests/contract/test_x.py') -match '^pwsh suite skipped') 'True'
    Test-Case 'lib/ changed: runs' (Get-Selected 'lib/x.ps1') 'would run: pwsh suite'
    Test-Case 'a pwsh test changed: runs' (Get-Selected 'tests/x.tests.ps1') 'would run: pwsh suite'
    Test-Case 'phasekit.json changed: runs' (Get-Selected 'phasekit.json') 'would run: pwsh suite'
    $env:PHASEKIT_FULL_GATES = '1'
    Test-Case 'PHASEKIT_FULL_GATES=1: runs' (Get-Selected '') 'would run: pwsh suite'
    $env:PHASEKIT_FULL_GATES = $null
}
finally {
    $env:PHASEKIT_FULL_GATES = $savedFull
    $env:PHASEKIT_HOME = $savedHome
    Remove-Item -LiteralPath $root -Recurse -Force -ErrorAction SilentlyContinue
}

Write-Host ''
if ($fails -gt 0) { Write-Host "$fails failing" -ForegroundColor Red; exit 1 }
Write-Host 'all green.' -ForegroundColor Green
