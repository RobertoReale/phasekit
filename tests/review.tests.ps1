<#
    The independent reviewer and the fix rounds. The pure parts first (settings, verdicts,
    prompts), then `phasekit auto` driven end to end against a fake claude
    (tests/fake-claude/claude.ps1, or tests/fakes/claude.py with PK_FAKES=python), so the
    loop that decides between merging, another round and a stop is tested as it runs, without
    spending anything. This file has the gates and their fix rounds; the reviewer's verdicts
    are in review-verdict and review-trust.tests.ps1, so the files run in parallel.

        pwsh -NoProfile -File tests/review.tests.ps1
#>
. (Join-Path $PSScriptRoot 'review.setup.ps1')

try {
    Write-Host 'the settings'

    $cfgFile = Join-Path $root 'phasekit.json'
    Set-Content -LiteralPath $cfgFile -Value '{ "gates": [] }'
    $c = Get-PhaseKitConfig -Path $cfgFile
    Test-Case 'review is off by default' $c.review 'False'
    Test-Case 'and no fix rounds: a rejection stops, as before' @($c.fixRounds).Count 0
    Test-Case 'the reviewer defaults to opus/high' "$($c.reviewModel)/$($c.reviewEffort)" 'opus/high'
    Set-Content -LiteralPath $cfgFile -Value '{ "gates": [], "review": true, "reviewModel": "sonnet", "fixRounds": ["same", "opus/xhigh", "opus"] }'
    $c = Get-PhaseKitConfig -Path $cfgFile
    $r = @(Get-FixRounds -Config $c)
    Test-Case 'three rounds are read' $r.Count 3
    Test-Case '"same" keeps the target''s model' "$($null -eq $r[0].model)" 'True'
    Test-Case 'a model and an effort' "$($r[1].model)/$($r[1].effort)" 'opus/xhigh'
    Test-Case 'a model alone' "$($r[2].model)/$($null -eq $r[2].effort)" 'opus/True'
    Set-Content -LiteralPath $cfgFile -Value '{ "gates": [], "fixRounds": ["opus xhigh"] }'
    $threw = $false
    try { $null = Get-PhaseKitConfig -Path $cfgFile } catch { $threw = $_.Exception.Message -match 'fixRounds' }
    Test-Case 'a malformed round is refused at load, not hours later' $threw 'True'

    Set-Content -LiteralPath $cfgFile -Value '{ "gates": [], "review": true, "autoSequence": [ "A.1", { "target": "A.2", "review": false }, { "target": "A.3" } ] }'
    $c = Get-PhaseKitConfig -Path $cfgFile
    $seq = @(Get-AutoSequence -Config $c)
    Test-Case 'a bare target follows the global switch' (Test-ReviewWanted -Config $c -Item $seq[0]) 'True'
    Test-Case 'an entry can turn it off for itself' (Test-ReviewWanted -Config $c -Item $seq[1]) 'False'
    Test-Case 'an entry that says nothing follows the global' (Test-ReviewWanted -Config $c -Item $seq[2]) 'True'
    $c.review = $false
    $one = [pscustomobject]@{ review = $true }
    Test-Case 'and one can turn it on with the global off' (Test-ReviewWanted -Config $c -Item $one) 'True'

    Write-Host 'reading a verdict'

    Test-Case 'PASS' (ConvertFrom-ReviewVerdict -Text "ok`nVERDICT: PASS").verdict 'PASS'
    $f = ConvertFrom-ReviewVerdict -Text "Read it.`n**VERDICT: FAIL**`n1. a.ts:3 - wrong - test"
    Test-Case 'FAIL, in bold' $f.verdict 'FAIL'
    Test-Case 'with its findings' $f.findings '1. a.ts:3 - wrong - test'
    Test-Case 'no verdict is inconclusive, never a pass' (ConvertFrom-ReviewVerdict -Text 'Looks fine to me.').verdict 'INCONCLUSIVE'
    Test-Case 'only the last verdict counts' (ConvertFrom-ReviewVerdict -Text "Format: VERDICT: PASS`nVERDICT: FAIL`n1. x").verdict 'FAIL'
    Test-Case 'a PASS carries no findings' (ConvertFrom-ReviewVerdict -Text "VERDICT: PASS`nnits").findings ''

    Write-Host 'what each side is told'

    $pc = [pscustomobject]@{ plan = (Join-Path $root 'nope.md'); codeDir = $root; gates = @([pscustomobject]@{ name = 'unit' }) }
    $p = Get-ReviewPrompt -Config $pc -Target 'A.1' -Base 'abc' -Branch 'plan/phase-A.1'
    Test-Case 'the reviewer gets the diff to read' ($p -match 'git diff abc\.\.plan/phase-A\.1') 'True'
    Test-Case 'is told it cannot change anything' ($p -match 'cannot change anything') 'True'
    Test-Case 'and that an invented finding is a cost' ($p -match 'invented') 'True'
    Test-Case 'a first review has no previous round' ($p -match 'previous review') 'False'
    $p2 = Get-ReviewPrompt -Config $pc -Target 'A.1' -Base 'abc' -Branch 'b' -Previous ([pscustomobject]@{ findings = 'F1'; answer = 'A1' })
    Test-Case 'a second review sees the findings and the answer' (($p2 -match 'F1') -and ($p2 -match 'A1')) 'True'
    $m = Get-RejectionMessage -Target 'A.1' -Kind 'review' -Detail '1. x' -Round '1 of 2'
    Test-Case 'the builder may refute a finding with evidence' ($m -match 'do not change the code for') 'True'
    Test-Case 'and may never weaken a test' ($m -match 'Never weaken') 'True'
    Test-Case 'a gate rejection says reproduce first' ((Get-RejectionMessage -Target 'A.1' -Kind 'gates' -Detail 'x') -match 'Reproduce') 'True'

    Write-Host 'the loop, end to end against a fake claude'

    # 1. Both off: exactly the old path.
    $p = New-Project 'plain' @{} -Good
    $r = Invoke-Sequence $p @{}
    Test-Case 'off: one run, merged' "$($r.calls -join ';')|$($r.merged)" 'run sonnet medium|True'

    # 2. Gates red, nothing configured: the old stop.
    $p = New-Project 'gates-stop' @{}
    $r = Invoke-Sequence $p @{}
    Test-Case 'no rounds: a red gate stops the sequence' "$($r.code)|$($r.merged)" '1|False'
    Test-Case 'with the old stop note' ($r.stop -match 'gate\(s\) failing') 'True'

    # 3. Gates red, two rounds; the first fails, the second (stronger) fixes it.
    $p = New-Project 'escalate' @{ fixRounds = @('same', 'opus/xhigh') }
    $r = Invoke-Sequence $p @{ PK_FIX_AT = '2' }
    Test-Case 'escalation: merged after the second round' "$($r.code)|$($r.merged)" '0|True'
    Test-Case 'the first round ran on the target''s own model' $r.calls[1] 'resume sonnet medium'
    Test-Case 'the second on the stronger one' $r.calls[2] 'resume opus xhigh'
    Test-Case 'and was told what failed' ($r.prompts -match 'phasekit ran the gates on your branch') 'True'

    # 4. Rounds run out: the stop says so.
    $p = New-Project 'exhausted' @{ fixRounds = @('same') }
    $r = Invoke-Sequence $p @{ PK_FIX_AT = '9' }
    Test-Case 'rounds exhausted: stopped, not merged' "$($r.code)|$($r.merged)" '1|False'
    Test-Case 'the stop note counts the rounds' ($r.stop -match 'after 1 fix round') 'True'
}
finally {
    Remove-Item -LiteralPath $root -Recurse -Force -ErrorAction SilentlyContinue
}

Write-Host ''
if ($fails -gt 0) { Write-Host "$fails failing" -ForegroundColor Red; exit 1 }
Write-Host 'all green.' -ForegroundColor Green
