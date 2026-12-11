<#
    The arbiter: a target that stops with a question is answered by an independent
    read-only model when the answer is technical, and reaches a person otherwise. Unit
    cases first, then `phasekit auto` end to end against the fake claude. A tampering
    arbiter and a question in a fix round are in arbiter-edge.tests.ps1, so the files run
    in parallel.

        pwsh -NoProfile -File tests/arbiter.tests.ps1
#>
. (Join-Path $PSScriptRoot 'arbiter.setup.ps1')

try {
    Write-Host 'reading a decision'
    $d = ConvertFrom-ArbiterDecision -Text "I read it.`n`nDECISION: ANSWER`nTake option (a); finish, run the gates, commit."
    Test-Case 'an answer' "$($d.decision)|$($d.text)" 'ANSWER|Take option (a); finish, run the gates, commit.'
    $d = ConvertFrom-ArbiterDecision -Text "The format is DECISION: ANSWER or ...`n**DECISION: ESCALATE**`nA product choice."
    Test-Case 'only the last line counts, markdown and all' "$($d.decision)|$($d.text)" 'ESCALATE|A product choice.'
    Test-Case 'an empty answer answers nothing' (ConvertFrom-ArbiterDecision -Text "DECISION: ANSWER`nok").decision 'NONE'
    Test-Case 'no decision line, no decision' (ConvertFrom-ArbiterDecision -Text 'Thoughts.').decision 'NONE'

    Write-Host 'the prompt'
    $cfgDir = Join-Path $root 'cfg'
    New-Item -ItemType Directory -Path $cfgDir -Force | Out-Null
    Set-Content -LiteralPath (Join-Path $cfgDir 'PLAN.md') -Value "# Plan`n`n### A.1 - Budget`n`n**Done when.** under 15 KB`n"
    Set-Content -LiteralPath (Join-Path $cfgDir 'phasekit.json') -Value '{ "plan": "PLAN.md", "gates": [] }'
    $c = Get-PhaseKitConfig -Path (Join-Path $cfgDir 'phasekit.json')
    Test-Case 'off by default' "$($c.arbiter)|$($c.arbiterModel)|$($c.arbiterEffort)" 'False|opus|high'
    $p = Get-ArbiterPrompt -Config $c -Target 'A.1' -Problems 'no commits' -Question 'Option (a) or (b)?'
    Test-Case 'it carries the question' ($p -match 'Option \(a\) or \(b\)\?') 'True'
    Test-Case 'and the task, quoted' ($p -match 'under 15 KB') 'True'
    Test-Case 'and the line it may not cross' ($p -match 'lowers no bar' -and $p -match 'When in doubt, escalate') 'True'
    Set-Content -LiteralPath (Join-Path $cfgDir 'phasekit.json') -Value '{ "plan": "PLAN.md", "arbiter": true, "arbiterModel": "agy:gemini-4-hydrogen-high", "gates": [] }'
    $c = Get-PhaseKitConfig -Path (Join-Path $cfgDir 'phasekit.json')
    Test-Case 'any model, Antigravity too' "$($c.arbiter)|$($c.arbiterModel)" 'True|agy:gemini-4-hydrogen-high'
    Set-Content -LiteralPath (Join-Path $cfgDir 'phasekit.json') -Value '{ "arbiterModel": "opus high", "gates": [] }'
    $threw = $false
    try { $null = Get-PhaseKitConfig -Path (Join-Path $cfgDir 'phasekit.json') } catch { $threw = $_.Exception.Message -match 'arbiterModel' }
    Test-Case 'a model name with a typo is refused' $threw 'True'

    Write-Host 'the loop, end to end'

    # 1. Off: a question stops the sequence, as it always did.
    $r = Invoke-Sequence (New-Project 'off' @{}) @{ PK_ASK = '1' }
    Test-Case 'off: the question reaches a person' "$($r.code)|$($r.merged)|$($r.calls -join ';')" '1|False|run sonnet medium'

    # 2. On, a technical question: answered, recorded, carried on, merged.
    $r = Invoke-Sequence (New-Project 'answer' @{ arbiter = $true }) @{ PK_ASK = '1' }
    Test-Case 'answered: the target lands' "$($r.code)|$($r.merged)" '0|True'
    Test-Case 'run, the arbiter (read-only), then the same conversation' ($r.calls -join ';') 'run sonnet medium;arbiter opus high;resume sonnet medium'
    Test-Case 'the arbiter saw the question' ($r.prompts -match '(?s)=== arbiter.*Option \(a\) or option \(b\)\?') 'True'
    Test-Case 'the agent was told who answered' ($r.prompts -match 'Answer to your question, from the arbiter') 'True'
    Test-Case 'decisions.md has the question and the answer' (($r.decisions -match 'Option \(a\) or option \(b\)') -and ($r.decisions -match 'Take option \(a\)')) 'True'
    Test-Case 'the journal says so' ($r.journal -match 'the arbiter answered') 'True'

    # 3. A product choice: escalated, and the owner gets the arbiter's summary.
    $r = Invoke-Sequence (New-Project 'escalate' @{ arbiter = $true }) @{ PK_ASK = '1'; PK_ARBITER = 'ESCALATE' }
    Test-Case 'escalated: the sequence stops' "$($r.code)|$($r.merged)|$($r.calls -join ';')" '1|False|run sonnet medium;arbiter opus high'
    Test-Case 'the stop note carries the arbiter''s view' ($r.stop -match 'the arbiter, for the owner' -and $r.stop -match 'Recommend \(b\)') 'True'
    Test-Case 'nothing is recorded as decided' ([string]::IsNullOrEmpty($r.decisions)) 'True'

    # 4. No decision: the stop is the old one.
    $r = Invoke-Sequence (New-Project 'none' @{ arbiter = $true }) @{ PK_ASK = '1'; PK_ARBITER = 'NONE' }
    Test-Case 'no decision: a person decides' "$($r.code)|$($r.journal -match 'gave no decision')" '1|True'
}
finally {
    Remove-Item -LiteralPath $root -Recurse -Force -ErrorAction SilentlyContinue
}

Write-Host ''
if ($fails) { Write-Host "$fails failed." -ForegroundColor Red; exit 1 }
Write-Host 'all green.' -ForegroundColor Green
