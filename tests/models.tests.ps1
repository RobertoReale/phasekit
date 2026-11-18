<#
    Choosing the model: tiers and autoTier, the per-CLI prompt notes, several reviewers,
    limitFallback, and Antigravity's usage in `phasekit spend`. Unit cases first, then
    `phasekit auto` end to end against the fake claude and the fake agy: a tier picked
    automatically, and two reviewers. The limit and account scenarios are in
    models-fallback, models-accounts and models-login.tests.ps1, so the files run in parallel.

        pwsh -NoProfile -File tests/models.tests.ps1
#>
. (Join-Path $PSScriptRoot 'models.setup.ps1')

try {
    Write-Host 'reading a task''s tier from the plan'

    Test-Case 'races, invariants, data loss: hard' (Get-TaskTier -Config (New-Config $hardSection @{}) -Target 'A.1').tier 'hard'
    Test-Case 'README and screenshots: mechanical' (Get-TaskTier -Config (New-Config $mechSection @{}) -Target 'A.1').tier 'mechanical'
    Test-Case 'nothing either way: standard' (Get-TaskTier -Config (New-Config $plainSection @{}) -Target 'A.1').tier 'standard'
    $long = "### A.1 - Big`n`n**Problem.** " + ((1..950 | ForEach-Object { 'word' }) -join ' ') + "`n`n**Done when.** x"
    Test-Case 'a very long section is hard' (Get-TaskTier -Config (New-Config $long @{}) -Target 'A.1').tier 'hard'
    Test-Case 'the reason names what it found' ((Get-TaskTier -Config (New-Config $hardSection @{}) -Target 'A.1').why -match 'race') 'True'

    Write-Host 'which model a target gets'

    Test-Case 'nothing set: the configured model' (Get-Pick (New-Config $hardSection @{})) 'opus/medium'
    Test-Case 'autoTier, hard, no tiers: the model at xhigh' (Get-Pick (New-Config $hardSection @{ autoTier = $true })) 'opus/xhigh'
    Test-Case 'autoTier, mechanical, no tiers: sonnet/medium' (Get-Pick (New-Config $mechSection @{ autoTier = $true })) 'sonnet/medium'
    $tiers = @{ mechanical = 'agy:gemini-3.8-flash-medium'; standard = 'sonnet/high'; hard = 'opus/max' }
    Test-Case 'the person''s tiers are used' (Get-Pick (New-Config $mechSection @{ autoTier = $true; tiers = $tiers })) 'agy:gemini-3.8-flash-medium/'
    Test-Case 'a tier named on the entry, without autoTier' (Get-Pick (New-Config $plainSection @{ tiers = $tiers; autoSequence = @(@{ target = 'A.1'; tier = 'hard' }) })) 'opus/max'
    Test-Case 'an entry''s model beats any tier' (Get-Pick (New-Config $hardSection @{ autoTier = $true; tiers = $tiers; autoSequence = @(@{ target = 'A.1'; model = 'haiku' }) })) 'haiku/'
    Test-Case 'an entry''s effort applies on top of its tier' (Get-Pick (New-Config $plainSection @{ tiers = $tiers; autoSequence = @(@{ target = 'A.1'; tier = 'standard'; effort = 'low' }) })) 'sonnet/low'
    $agyHard = Get-TierSpec -Config (New-Config $plainSection @{ model = 'agy:gemini-4-argon-high' }) -Tier 'hard'
    Test-Case 'an agy model gets no effort of its own' "$($agyHard.model)|$($null -eq $agyHard.effort)" 'agy:gemini-4-argon-high|True'
    $threw = $false
    try { $null = New-Config $plainSection @{ tiers = @{ easy = 'sonnet' } } } catch { $threw = $_.Exception.Message -match 'mechanical, standard and hard' }
    Test-Case 'an unknown tier name is refused' $threw 'True'
    $threw = $false
    # Entries are read when the sequence is, not when the config is.
    try { $null = Get-AutoSequence -Config (New-Config $plainSection @{ autoSequence = @(@{ target = 'A.1'; tier = 'medium' }) }) } catch { $threw = $_.Exception.Message -match 'tier' }
    Test-Case 'an unknown tier on an entry is refused' $threw 'True'
    Test-Case 'an agy label has no effort' (Format-ModelLabel -Model 'agy:x-high' -Effort 'high') 'agy:x-high'
    Test-Case 'a Claude label has it' (Format-ModelLabel -Model 'opus' -Effort 'high') 'opus/high'

    Write-Host 'what each CLI is told'

    $c = New-Config $plainSection @{}
    Set-Content -LiteralPath (Join-Path $c.workingDir 'CLAUDE.md') -Value '# rules'
    $n = Get-BackendNote -Config $c -Model 'agy:gemini-x'
    Test-Case 'agy is pointed at CLAUDE.md, which it does not load' ($n -match 'PROJECT INSTRUCTIONS.*CLAUDE\.md') 'True'
    Test-Case 'and given the working discipline' ($n -match 'never guess') 'True'
    $n = Get-BackendNote -Config $c -Model 'opus'
    Test-Case 'Claude is not pointed at its own CLAUDE.md' ($n -match 'PROJECT INSTRUCTIONS') 'False'
    Test-Case 'Claude is told the context is compacted' ($n -match 'compacted automatically') 'True'
    Set-Content -LiteralPath (Join-Path $c.workingDir 'AGENTS.md') -Value '# rules'
    Test-Case 'Claude is pointed at AGENTS.md' ((Get-BackendNote -Config $c -Model 'opus') -match 'AGENTS\.md') 'True'
    # A target with no prompt block falls back to a pointer prompt, which used to drop
    # every note: lessons, handoff, project rules.
    $c.model = 'agy:gemini-x'
    $pointer = Build-PhasePrompt -Config $c -Phase 'A.1' 6>$null
    Test-Case 'the pointer prompt keeps the notes' (($pointer -match 'PROJECT INSTRUCTIONS') -and ($pointer -match 'LESSONS FROM')) 'True'

    Write-Host 'settings'

    $c = New-Config $plainSection @{ reviewModel = @('opus', 'agy:gemini-4-hydrogen-high'); limitFallback = @('agy:claude-opus-5-5-high') }
    Test-Case 'several reviewers are read' ($c.reviewModels -join ',') 'opus,agy:gemini-4-hydrogen-high'
    Test-Case 'the first is reviewModel' $c.reviewModel 'opus'
    Test-Case 'limitFallback is read' ($c.limitFallback -join ',') 'agy:claude-opus-5-5-high'
    $threw = $false
    try { $null = New-Config $plainSection @{ limitFallback = @('opus xhigh') } } catch { $threw = $_.Exception.Message -match 'limitFallback' }
    Test-Case 'a malformed fallback is refused' $threw 'True'

    Write-Host 'Antigravity''s usage in phasekit spend'

    $log = Join-Path $root 'agy-spend.log'
    @(
        '{"event":"step_update","step_update":{"conversation_id":"c","step_index":1,"state":"DONE","step_type":"agent_response","usage":{"input_tokens":1000,"output_tokens":50,"thinking_tokens":10,"cache_read_tokens":9000,"total_tokens":1060}}}'
        '{"event":"step_update","step_update":{"conversation_id":"c","step_index":3,"state":"DONE","step_type":"agent_response","text_delta":"x","usage":{"input_tokens":200,"output_tokens":5,"thinking_tokens":0,"cache_read_tokens":11000,"total_tokens":205}}}'
    ) | Set-Content -LiteralPath $log
    $s = Get-LogSpend -LogPath $log
    Test-Case 'each response is one request' $s.requests 2
    Test-Case 'the context is input plus cached read' $s.peak 11200
    Test-Case 'thinking counts as output' $s.output 65

    Write-Host 'the loop, end to end'

    # 1. autoTier sends a mechanical task to the mechanical tier's model, and says why.
    $p = New-Project 'tier' @{ autoTier = $true; tiers = @{ mechanical = 'agy:gemini-flash-fake' } } -Section $mechSection -Good
    $r = Invoke-Sequence $p @{}
    Test-Case 'a mechanical task runs on the mechanical tier' "$($r.code)|$($r.merged)|$($r.calls -join ';')" '0|True|agy-run gemini-flash-fake '
    Test-Case 'the journal says which model and why' ($r.journal -match 'agy:gemini-flash-fake \(mechanical \(auto: mentions') 'True'
    Test-Case 'agy was pointed at CLAUDE.md' ($r.prompts -match 'PROJECT INSTRUCTIONS') 'True'

    # 3. Two reviewers of different families: one passes, one rejects - rejected; fixed;
    #    both pass - merged.
    $p = New-Project 'two-reviewers' @{ review = $true; reviewModel = @('opus', 'agy:gemini-fake'); fixRounds = @('same') } -Good
    $r = Invoke-Sequence $p @{ PK_REVIEWS = 'PASS,PASS'; PK_AGY_REVIEWS = 'FAIL,PASS' }
    Test-Case 'one rejection is enough to send it back' "$($r.code)|$($r.merged)" '0|True'
    Test-Case 'both reviewed, twice, around the fix' ($r.calls -join ';') 'run sonnet medium;review opus high;agy-review gemini-fake plan;resume sonnet medium;review opus high;agy-review gemini-fake plan'
    Test-Case 'the builder was told which reviewer said what' ($r.prompts -match '\[reviewer agy:gemini-fake\]') 'True'
}
finally {
    $env:PATH = $savedPath
    Remove-Item -LiteralPath $root -Recurse -Force -ErrorAction SilentlyContinue
}

Write-Host ''
if ($fails -gt 0) { Write-Host "$fails failing" -ForegroundColor Red; exit 1 }
Write-Host 'all green.' -ForegroundColor Green
