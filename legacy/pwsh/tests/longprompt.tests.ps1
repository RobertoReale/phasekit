<#
    Long prompts and failed reviewers (task 1.11): a prompt too long for a command line
    reaches the fake claude and the fake agy whole, through a file; an agy reviewer's diff is
    capped; and a reviewer that cannot even start leaves the other reviewer's verdict in force.

        pwsh -NoProfile -File tests/longprompt.tests.ps1
#>
. (Join-Path $PSScriptRoot 'review.setup.ps1')   # Test-Case, $root, New-Project, the fakes

# Invoke-OneReview, Invoke-Review and what they call from bin/phasekit.ps1, which is a script
# with a main and so cannot be dot-sourced whole.
$ast = [System.Management.Automation.Language.Parser]::ParseFile((Resolve-Path $phasekit).ProviderPath, [ref] $null, [ref] $null)
foreach ($name in 'Invoke-Review', 'Invoke-OneReview', 'Resume-RefusedReadOnlyRun') {
    $def = $ast.Find({ param($n) $n -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -eq $name }, $true)
    . ([scriptblock]::Create($def.Extent.Text))
}

# No agy at all, where a test says so: its launch then throws, as a launch Windows refuses
# does. The real agy of this machine is never run - every other call finds the fake first.
$realAgy = ${function:Get-AgyExecutable}
$script:NoAgy = $false
function Get-AgyExecutable { if ($script:NoAgy) { return $null } & $realAgy }

$names = @('PATH', 'PK_FAKE_DIR', 'PK_REVIEWS', 'PK_AGY_REVIEWS', 'PK_AGY_DENY', 'PK_AGY_LIMIT', 'PHASEKIT_HOME')
$saved = @{}
foreach ($k in $names) { $saved[$k] = [Environment]::GetEnvironmentVariable($k) }
$sep = [IO.Path]::PathSeparator
$env:PATH = "$fakeClaude$sep$fakeAgy$sep$env:PATH"
$env:PHASEKIT_HOME = Join-Path $root 'home'

# Every kind of character a prompt carries and a command line mangles: quotes, backslashes,
# accents, dashes, newlines.
function New-LongPrompt([int] $Length, [string] $Head) {
    $line = 'Line with "quotes", a C:\path\ending\, accents è à ü, a dash - and a tab	end.'
    $sb = [System.Text.StringBuilder]::new($Head + "`n")
    for ($i = 0; $sb.Length -lt $Length; $i++) { [void] $sb.Append("$i $line`n") }
    return $sb.ToString().Substring(0, $Length)
}
function Read-Fake([string] $Dir, [string] $File) {
    $p = Join-Path $Dir $File
    if (Test-Path -LiteralPath $p) { return [System.IO.File]::ReadAllText($p, [System.Text.UTF8Encoding]::new($false)) } else { return '' }
}

try {
    Write-Host 'a prompt too long for a command line'
    $dir = Join-Path $root 'unit'
    $short = ConvertTo-PromptFileArgs -ClaudeArgs @('-p', 'short', '--model', 'sonnet') -Dir $dir -Target 'A.1'
    Test-Case 'a short prompt stays on the command line' "$($short.args -join ' ')|$($null -eq $short.file)" '-p short --model sonnet|True'
    $long = New-LongPrompt 60000 'Do the task.'
    $conv = ConvertTo-PromptFileArgs -ClaudeArgs @('-p', $long, '--model', 'sonnet') -Dir $dir -Target 'A/1 x'
    Test-Case 'a long one goes to prompt-<target>-<stamp>.md' ((Split-Path -Leaf $conv.file) -match '^prompt-A_1_x-\d{8}-\d{6}\.md$') 'True'
    Test-Case 'in the directory given' ((Split-Path -Parent $conv.file) -eq (Resolve-Path $dir).ProviderPath) 'True'
    Test-Case 'whole, byte for byte' ([System.IO.File]::ReadAllText($conv.file) -ceq $long) 'True'
    Test-Case 'the command line gets a short prompt' ($conv.args[1].Length -le $script:MaxCommandLinePrompt) 'True'
    Test-Case 'that names the file' ($conv.args[1] -match [regex]::Escape("Prompt file: $($conv.file)")) 'True'
    Test-Case 'and says to read it first and follow it' ($conv.args[1] -match 'Read that file first' -and $conv.args[1] -match 'follow it exactly') 'True'
    Test-Case 'the other arguments are left alone' "$($conv.args[0])|$($conv.args[2..3] -join ' ')" '-p|--model sonnet'
    $again = ConvertTo-PromptFileArgs -ClaudeArgs @('-p', $long) -Dir $dir -Target 'A/1 x'
    Test-Case 'a second one in the same second gets a file of its own' ($again.file -ne $conv.file) 'True'

    Write-Host '60,000 characters through the fake CLIs'
    $cfg = [pscustomobject]@{ maxRetries = 1; maxContextRestarts = 0; waitMinutes = 1; stallMinutes = 0; agyCredits = $false
                              switchAccounts = $false; limitFallback = @(); logDir = (Join-Path $root 'logs') }
    New-Item -ItemType Directory -Path $cfg.logDir -Force | Out-Null
    $work = Join-Path $root 'work'
    New-Item -ItemType Directory -Path $work -Force | Out-Null
    foreach ($model in 'sonnet', 'agy:gemini-fake') {
        $fake = Join-Path $root ("fake-" + ($model -replace '\W', '_'))
        New-Item -ItemType Directory -Path $fake -Force | Out-Null
        $env:PK_FAKE_DIR = $fake
        $env:PK_REVIEWS = 'PASS'
        # A read-only run (the reviewer's tools): neither fake commits anything for it.
        $common = @('--model', $model, '--output-format', 'stream-json', '--verbose', '--allowedTools', 'Read', 'Grep')
        $log = Join-Path $cfg.logDir ("long-" + ($model -replace '\W', '_') + '.log')
        Push-Location $work
        try {
            $code = Invoke-AgentWithLimitRetry -Config $cfg -Phase 'A.1' -FirstArgs (@('-p', $long) + $common) `
                -LogPath $log -SessionFile (Join-Path $root 'session') -Common $common 6>$null
        }
        finally { Pop-Location }
        $seen = Read-Fake $fake 'prompts.txt'
        $via = @((Read-Fake $fake 'promptfiles.txt') -split "`r?`n" | Where-Object { $_ })
        Test-Case "$model : the run ends cleanly" $code 0
        Test-Case "$model : the agent read all 60,000 characters" ($seen.Contains($long)) 'True'
        Test-Case "$model : through a file, with a short command line" ($via.Count -eq 1 -and [int] ($via[0] -split ' ')[0] -le $script:MaxCommandLinePrompt) 'True'
        Test-Case "$model : the file is gone when the run ends" (@(Get-ChildItem -LiteralPath $cfg.logDir -Filter 'prompt-*.md').Count) 0
    }

    Write-Host 'an agy reviewer''s diff'
    $p = New-Project 'diffcap' @{ reviewModel = 'agy:gemini-fake' }
    $c = Get-PhaseKitConfig -Path (Join-Path $p.repo 'phasekit.json')
    $diff = ((1..900 | ForEach-Object { "+line $_ of a long change, with enough text to make it long" }) -join "`n")
    $stat = " big.txt | 900 +++++`n 1 file changed, 900 insertions(+)"
    $prompt = Get-ReviewPrompt -Config $c -Target 'A.1' -Base 'main' -Branch 'plan/phase-A.1' -Diff $diff -DiffStat $stat
    $shown = ($prompt -split '--- diff ---', 2)[1] -split '\[\.\.\. the diff is', 2
    Test-Case 'is cut to 20,000 characters' ($shown.Count -eq 2 -and $shown[0].Trim().Length -le $script:ReviewDiffMaxChars) 'True'
    Test-Case 'at a line end, not mid-line' ($shown[0] -match '(?s)make it long\s*$') 'True'
    Test-Case 'with every file it changes (--stat)' ($prompt.Contains($stat)) 'True'
    Test-Case 'and how to read the rest, read-only' ($prompt -match [regex]::Escape('git diff main..plan/phase-A.1 -- <path>')) 'True'
    $small = Get-ReviewPrompt -Config $c -Target 'A.1' -Base 'main' -Branch 'plan/phase-A.1' -Diff "+one line" -DiffStat $stat
    Test-Case 'a short diff is given whole' ($small -match '\+one line' -and $small -notmatch 'the diff is \d+ characters') 'True'

    Write-Host 'reviewers, one of which cannot start'
    $p = New-Project 'reviewers' @{ review = $true; reviewModel = @('sonnet', 'agy:gemini-fake') } -Good
    git -C $p.repo checkout -q -b 'plan/phase-A.1' 2>$null
    # A diff as long as task 2.1's (about 40,000 characters), which took the review down.
    Set-Content -LiteralPath (Join-Path $p.repo 'work.txt') -Value (New-LongPrompt 40000 'work')
    $plan = Get-Content -LiteralPath (Join-Path $p.repo 'PLAN.md') -Raw
    Set-Content -LiteralPath (Join-Path $p.repo 'PLAN.md') -Value ($plan -replace '- \[ \] A\.1', '- [x] A.1') -NoNewline
    git -C $p.repo add -A 2>$null; git -C $p.repo commit -q -m 'feat: A.1' 2>$null
    $c = Get-PhaseKitConfig -Path (Join-Path $p.repo 'phasekit.json')
    Test-Case 'two reviewers configured' ($c.reviewModels -join ',') 'sonnet,agy:gemini-fake'
    $env:PK_FAKE_DIR = $p.fake
    function Invoke-TestReview([string] $Verdicts, [bool] $NoAgy, $Config = $c) {
        Remove-Item -LiteralPath (Join-Path $p.fake 'calls.txt'), (Join-Path $p.fake 'prompts.txt'), (Join-Path $p.fake 'promptfiles.txt') -ErrorAction SilentlyContinue
        $env:PK_REVIEWS = $Verdicts
        $script:NoAgy = $NoAgy
        Push-Location $p.repo
        try { return (Invoke-Review -Config $Config -Target 'A.1' 6>$null) }
        finally { Pop-Location; $script:NoAgy = $false }
    }

    $r = Invoke-TestReview 'PASS' $false
    Test-Case 'both run: the agy one is given a 40,000-character diff' "$($r.verdict)|$((Read-Fake $p.fake 'calls.txt') -match 'agy-review')" 'PASS|True'
    Test-Case 'through a file' ((Read-Fake $p.fake 'promptfiles.txt') -match 'prompt-A\.1-') 'True'
    Test-Case 'capped, with the stat' ((Read-Fake $p.fake 'prompts.txt') -match 'the diff is \d+ characters and stops here') 'True'

    $r = Invoke-TestReview 'PASS' $true
    Test-Case 'agy cannot start, Claude passes: PASS' $r.verdict 'PASS'
    $r = Invoke-TestReview 'FAIL' $true
    Test-Case 'agy cannot start, Claude fails it: FAIL' $r.verdict 'FAIL'
    Test-Case 'with Claude''s findings' ($r.findings -match '\[reviewer sonnet\]' -and $r.findings -notmatch 'agy:gemini-fake') 'True'

    $one = [pscustomobject] @{}
    foreach ($q in $c.PSObject.Properties) { $one | Add-Member -NotePropertyName $q.Name -NotePropertyValue $q.Value }
    $one.reviewModel = 'agy:gemini-fake'; $one.reviewModels = @('agy:gemini-fake')
    $r = Invoke-TestReview 'PASS' $true $one
    Test-Case 'agy alone cannot start: INCONCLUSIVE' $r.verdict 'INCONCLUSIVE'
    Test-Case 'with the error as its finding' ($r.findings -match '^the reviewer failed: .*Antigravity CLI') 'True'
    Test-Case 'which its log keeps' ((Get-Content -LiteralPath $r.log -Raw) -match 'The reviewer failed') 'True'

    # A throw from anywhere else in a reviewer (preparing its prompt, say) is caught by
    # Invoke-Review itself.
    function Invoke-OneReview { param($Config, $Target, $Previous)
        if ($Config.reviewModel -like 'agy:*') { throw 'The filename or extension is too long.' }
        return [pscustomobject]@{ verdict = $env:PK_REVIEWS; findings = $(if ($env:PK_REVIEWS -eq 'FAIL') { '1. a.txt:1 - wrong' } else { '' }); log = 'claude.log' }
    }
    $flip = [pscustomobject] @{}
    foreach ($q in $c.PSObject.Properties) { $flip | Add-Member -NotePropertyName $q.Name -NotePropertyValue $q.Value }
    $flip.reviewModels = @('agy:gemini-fake', 'sonnet')
    $r = Invoke-TestReview 'PASS' $false $flip
    Test-Case 'a reviewer that throws first: the next one''s PASS stands' "$($r.verdict)|$($r.log)" 'PASS|claude.log'
    $r = Invoke-TestReview 'FAIL' $false $flip
    Test-Case 'and its FAIL' $r.verdict 'FAIL'
    $r = Invoke-TestReview 'INCONCLUSIVE' $false $flip
    Test-Case 'none could say: the error is among the findings' ($r.verdict -eq 'INCONCLUSIVE' -and $r.findings -match 'agy:gemini-fake: the reviewer failed: The filename or extension is too long') 'True'
}
finally {
    foreach ($k in $names) { [Environment]::SetEnvironmentVariable($k, $saved[$k]) }
    Remove-Item -LiteralPath $root -Recurse -Force -ErrorAction SilentlyContinue
}

Write-Host ''
if ($fails -gt 0) { Write-Host "$fails failing" -ForegroundColor Red; exit 1 }
Write-Host 'all green.' -ForegroundColor Green
