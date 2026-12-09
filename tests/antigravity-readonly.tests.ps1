<#
    A read-only Antigravity run (the reviewer, the arbiter) and a refused command. agy
    1.5.11 refuses, in headless mode, any command outside the allow rule, and a refusal
    ends the run: SUCCESS, an empty response, a denied_actions entry. The rule is checked
    with .NET regex against the six commands measured against agy; then, end to end with
    the fake agy (PK_AGY_DENY), a refused review or arbiter is resumed once and its answer
    counts, and a second refusal leaves the review INCONCLUSIVE as before.

        pwsh -NoProfile -File tests/antigravity-readonly.tests.ps1
#>
. (Join-Path $PSScriptRoot 'arbiter.setup.ps1')
$fakeBin = $fakeAgy + [IO.Path]::PathSeparator + $fakeClaude
# The rule is read from the command phasekit builds in this process, and building it looks agy
# up: the fake, so the test needs no real agy (a CI runner has none) and never reaches one.
$savedPath = $env:PATH
$env:PATH = $fakeBin + [IO.Path]::PathSeparator + $env:PATH

try {
    Write-Host 'the allow rule'
    $c = ConvertTo-AgentCommand -ClaudeArgs @('-p', 'review', '--model', 'agy:m', '--allowedTools', 'Read', '--disallowedTools', 'Edit')
    $settings = $c.args[[array]::IndexOf($c.args, '--settings') + 1] | ConvertFrom-Json
    $allow = @($settings.permissions.allow)
    $prefix = 'command(regex:'
    $shaped = $allow[0].StartsWith($prefix) -and $allow[0].EndsWith([string] [char] 41)
    Test-Case 'one rule, for commands, as a regex' "$($allow.Count)|$shaped" '1|True'
    $rule = $allow[0].Substring($prefix.Length, $allow[0].Length - $prefix.Length - 1)
    Test-Case 'the rule is the one phasekit tells the agent' ($rule -ceq $script:AgyReadOnlyRegex) 'True'
    Test-Case 'anchored at both ends' "$($rule.StartsWith('^'))|$($rule.EndsWith('$'))" 'True|True'
    # The six commands measured against agy 1.5.11, with what agy did with each.
    $measured = [ordered]@{
        'git log --oneline -1'                                 = $true
        'git status; git log --stat -1'                        = $true
        'git status && git log --oneline -1'                   = $true
        'git log -1 --format="%h %s"'                          = $true
        'git log --oneline -1; Get-Date -Format yyyy'          = $false
        'git log --oneline -1 | Select-Object -First 1'        = $false
    }
    foreach ($k in $measured.Keys) {
        $word = if ($measured[$k]) { 'allowed' } else { 'refused' }
        Test-Case "$word : $k" ([regex]::IsMatch($k, $rule)) $measured[$k]
    }
    # And what the rule is for: nothing that writes, runs another program, or substitutes.
    foreach ($k in @('git commit -m x', 'git status > out.txt', 'git log $(Remove-Item x)', 'git show `whoami`',
                     'git log; git push', 'Remove-Item -Recurse .; git status', "git status`ngit push",
                     'git diff --output=x', 'git diff --output x', 'git log --output=x', 'git show --output=x',
                     'git diff "--output=x"', 'git diff --"output"=x',
                     'git diff \--output=x', 'git diff \--output x', 'git log \--output=x', 'git show \--output=x')) {
        Test-Case "refused : $($k -replace "`n", '\n')" ([regex]::IsMatch($k, $rule)) 'False'
    }
    foreach ($k in @('git diff --output-indicator-new=+', 'git diff --output-indicator-old=-',
                     'git diff -- main.py', 'git diff --stat --cached')) {
        Test-Case "allowed : $k" ([regex]::IsMatch($k, $rule)) 'True'
    }

    Write-Host 'telling the agent the rule'
    $cfgDir = Join-Path $root 'cfg'
    New-Item -ItemType Directory -Path $cfgDir -Force | Out-Null
    Set-Content -LiteralPath (Join-Path $cfgDir 'PLAN.md') -Value "# Plan`n`n### A.1 - Budget`n`n**Done when.** under 15 KB`n"
    $cfgFile = Join-Path $cfgDir 'phasekit.json'
    Set-Content -LiteralPath $cfgFile -Value '{ "plan": "PLAN.md", "reviewModel": "agy:gemini-fake", "arbiterModel": "agy:gemini-fake", "gates": [] }'
    $agy = Get-PhaseKitConfig -Path $cfgFile
    Set-Content -LiteralPath $cfgFile -Value '{ "plan": "PLAN.md", "gates": [] }'
    $claude = Get-PhaseKitConfig -Path $cfgFile
    $told = { param($p) ($p -match 'alone or chained with ; or &&') -and ($p -match 'never with\s+Select-String') }
    Test-Case 'an agy reviewer is told the rule' (& $told (Get-ReviewPrompt -Config $agy -Target 'A.1' -Base 'a' -Branch 'b' -Diff 'diff --git a/x b/x')) 'True'
    Test-Case 'with or without the diff in its prompt' (& $told (Get-ReviewPrompt -Config $agy -Target 'A.1' -Base 'a' -Branch 'b')) 'True'
    Test-Case 'a Claude reviewer is not' (& $told (Get-ReviewPrompt -Config $claude -Target 'A.1' -Base 'a' -Branch 'b')) 'False'
    Test-Case 'an agy arbiter is told the rule' (& $told (Get-ArbiterPrompt -Config $agy -Target 'A.1' -Problems 'p' -Question 'q?')) 'True'
    Test-Case 'a Claude arbiter is not' (& $told (Get-ArbiterPrompt -Config $claude -Target 'A.1' -Problems 'p' -Question 'q?')) 'False'

    Write-Host 'recognising a refusal'
    $ev = { param($o) $o | ConvertTo-Json -Depth 8 -Compress }
    $refusedStep = & $ev @{ event = 'step_update'; step_update = @{ state = 'ERROR'; step_type = 'tool'; tool_info = @{ name = 'run_command'; parameters = @{ CommandLine = 'Get-Date | Out-String' } } } }
    $refused = & $ev @{ event = 'result'; result = @{ status = 'SUCCESS'; response = ''; denied_actions = @(@{ action = 'command'; display_name = 'Bash' }) } }
    $answered = & $ev @{ event = 'result'; result = @{ status = 'SUCCESS'; response = "VERDICT: PASS" } }
    $d = Get-AgyDenial -LogTail ((@('[phasekit] started', $refusedStep, 'jetski: no output produced - auto-denied.', $refused)) -join "`n")
    Test-Case 'a denied action, and the command refused' "$($d.denied)|$($d.command)" 'True|Get-Date | Out-String'
    $d = Get-AgyDenial -LogTail ((@($refused)) -join "`n")
    Test-Case 'a denial with no step seen still counts' "$($d.denied)|$($d.command)" 'True|'
    Test-Case 'an answer is no refusal' (Get-AgyDenial -LogTail $answered).denied 'False'
    Test-Case 'only the last run counts' (Get-AgyDenial -LogTail ((@($refusedStep, $refused, $answered)) -join "`n")).denied 'False'
    Test-Case 'an empty log is no refusal' (Get-AgyDenial -LogTail '').denied 'False'

    Write-Host 'the loop, end to end'

    # 1. The agy reviewer runs a command outside the rule and is refused: the same
    #    conversation is resumed once, and the verdict it then gives counts - a FAIL with
    #    no fix round stops the target, where an INCONCLUSIVE (2.) lets the gates merge it.
    $p = New-Project 'refused-once' @{ review = $true; reviewModel = 'agy:gemini-fake' }
    $r = Invoke-Sequence $p @{ PK_AGY_DENY = '1'; PK_REVIEWS = 'FAIL' }
    Test-Case 'resumed once, in the same conversation' ($r.calls -join ';') 'run sonnet medium;agy-review gemini-fake plan;agy-review gemini-fake plan'
    $second = ($r.prompts -split '=== agy-review')[2]
    Test-Case 'told what was refused, and to finish' (($second -match 'Your command was refused: Select-String') -and ($second -match 'give your verdict')) 'True'
    Test-Case 'and the rule again' ($second -match 'alone or chained') 'True'
    Test-Case 'the verdict counted: FAIL, stopped' "$($r.code)|$($r.merged)|$($r.stop -match 'work\.txt:1 - wrong')" '1|False|True'
    Test-Case 'the journal says it was resumed' ($r.journal -match 'the review was refused a command - resumed once') 'True'
    $log = Get-ChildItem -LiteralPath (Join-Path $p.repo 'logs') -Filter '*review*' -File | Select-Object -First 1
    $note = if ($log) { @(Get-Content -LiteralPath $log.FullName | Where-Object { $_.StartsWith('[phasekit] The read-only review was refused') }).Count } else { 0 }
    Test-Case 'and so does the review log' $note '1'

    # 2. Refused again after the resume: no third try, and the review is INCONCLUSIVE, so
    #    the gates decide alone as they did before.
    $p = New-Project 'refused-twice' @{ review = $true; reviewModel = 'agy:gemini-fake' }
    $r = Invoke-Sequence $p @{ PK_AGY_DENY = '2' }
    Test-Case 'refused twice: the gates decide, merged' "$($r.code)|$($r.merged)" '0|True'
    Test-Case 'one resume, no more' ($r.calls -join ';') 'run sonnet medium;agy-review gemini-fake plan;agy-review gemini-fake plan'
    Test-Case 'inconclusive' ($r.journal -match 'review inconclusive - the gates decide alone') 'True'

    # 3. The arbiter is refused too: resumed once, and its answer reaches the agent.
    $p = New-Project 'arbiter-refused' @{ arbiter = $true; arbiterModel = 'agy:gemini-fake' }
    $r = Invoke-Sequence $p @{ PK_ASK = '1'; PK_AGY_DENY = '1' }
    Test-Case 'a refused arbiter, resumed: merged' "$($r.code)|$($r.merged)" '0|True'
    Test-Case 'resumed once, then answered' ($r.calls -join ';') 'run sonnet medium;agy-arbiter gemini-fake plan;agy-arbiter gemini-fake plan;resume sonnet medium'
    Test-Case 'the journal says so' (($r.journal -match 'the arbiter was refused a command - resumed once') -and ($r.journal -match 'the arbiter answered')) 'True'
}
finally {
    $env:PATH = $savedPath
    Remove-Item -LiteralPath $root -Recurse -Force -ErrorAction SilentlyContinue
}

if ($fails) { Write-Host "$fails failing" -ForegroundColor Red; exit 1 }
Write-Host 'all green' -ForegroundColor Green
