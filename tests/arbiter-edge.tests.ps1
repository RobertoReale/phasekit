<#
    The arbiter, end to end: an arbiter that touched the repository, and a question asked in
    a fix round. Moved out of arbiter.tests.ps1 unchanged.

        pwsh -NoProfile -File tests/arbiter-edge.tests.ps1
#>
. (Join-Path $PSScriptRoot 'arbiter.setup.ps1')

try {
    Write-Host 'the loop, end to end: a void answer, and a question in a fix round'

    # 5. An arbiter that touched the repository: its answer is void.
    $r = Invoke-Sequence (New-Project 'tamper' @{ arbiter = $true }) @{ PK_ASK = '1'; PK_ARBITER = 'TAMPER' }
    Test-Case 'a tampering arbiter is not listened to' "$($r.code)|$($r.calls -join ';')" '1|run sonnet medium;arbiter opus high'
    Test-Case 'and the run says why' ($r.out -match 'decision is void') 'True'

    # 6. A fix round that stops to ask, as M7.2 did: answered, then reviewed again, merged.
    $r = Invoke-Sequence (New-Project 'after-fix' @{ arbiter = $true; review = $true; fixRounds = @('same') }) @{ PK_REVIEWS = 'FAIL,PASS'; PK_ASK_ON_FIX = '1' }
    Test-Case 'a question in a fix round is answered too' "$($r.code)|$($r.merged)" '0|True'
    Test-Case 'review, round, arbiter, answer, review' ($r.calls -join ';') 'run sonnet medium;review opus high;resume sonnet medium;arbiter opus high;resume sonnet medium;review opus high'
}
finally {
    Remove-Item -LiteralPath $root -Recurse -Force -ErrorAction SilentlyContinue
}

Write-Host ''
if ($fails) { Write-Host "$fails failed." -ForegroundColor Red; exit 1 }
Write-Host 'all green.' -ForegroundColor Green
