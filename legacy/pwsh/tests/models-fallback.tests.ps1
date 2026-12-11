<#
    Choosing the model, end to end: Claude's allowance spent, in the first run or in a fix
    round, hands the target over to limitFallback. Moved out of models.tests.ps1 unchanged.

        pwsh -NoProfile -File tests/models-fallback.tests.ps1
#>
. (Join-Path $PSScriptRoot 'models.setup.ps1')

try {
    Write-Host 'the loop, end to end: limitFallback'

    # 2. Claude's allowance is spent: the target goes on, on the fallback, and lands.
    $p = New-Project 'fallback' @{ limitFallback = @('agy:claude-opus-fake') } -Good
    $r = Invoke-Sequence $p @{ PK_CLAUDE_LIMIT = '1' }
    Test-Case 'a spent allowance hands over instead of waiting' "$($r.code)|$($r.merged)" '0|True'
    Test-Case 'claude first, then the fallback, fresh' ($r.calls -join ';') 'run sonnet medium;agy-fresh claude-opus-fake '
    Test-Case 'the new session is told why it takes over' ($r.prompts -match 'allowance ran out') 'True'
    Test-Case 'the journal says so' ($r.journal -match 'handing over to agy:claude-opus-fake') 'True'

    # 2g. What happened on 2026-11-17: the limit met in a fix round, not in the first run.
    #     The round goes on, on the fallback, told what it was fixing; the target lands.
    $p = New-Project 'fallback-in-round' @{ review = $true; fixRounds = @('same'); limitFallback = @('agy:claude-opus-fake') } -Good
    $r = Invoke-Sequence $p @{ PK_REVIEWS = 'FAIL,PASS'; PK_CLAUDE_LIMIT_KINDS = 'resume' }
    Test-Case 'a fix round that meets a limit falls back too' "$($r.code)|$($r.merged)" '0|True'
    Test-Case 'run, review, the round, the fallback, review' ($r.calls -join ';') 'run sonnet medium;review opus high;resume sonnet medium;agy-fresh claude-opus-fake ;review opus high'
    Test-Case 'the fallback was told what it was fixing' ($r.prompts -match '(?s)=== agy-fresh.*It had just been told this.*the work is wrong') 'True'
}
finally {
    $env:PATH = $savedPath
    Remove-Item -LiteralPath $root -Recurse -Force -ErrorAction SilentlyContinue
}

Write-Host ''
if ($fails -gt 0) { Write-Host "$fails failing" -ForegroundColor Red; exit 1 }
Write-Host 'all green.' -ForegroundColor Green
