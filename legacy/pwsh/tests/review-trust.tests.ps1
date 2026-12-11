<#
    The reviewer, end to end: no verdict, a reviewer that changed the repository, a target
    that opts out, and the read-only tools. Moved out of review.tests.ps1 unchanged.

        pwsh -NoProfile -File tests/review-trust.tests.ps1
#>
. (Join-Path $PSScriptRoot 'review.setup.ps1')

try {
    Write-Host 'the loop, end to end: what a review is trusted with'

    # 7. No verdict: the gates decide alone, and it is said.
    $p = New-Project 'review-none' @{ review = $true } -Good
    $r = Invoke-Sequence $p @{ PK_REVIEWS = 'NONE' }
    Test-Case 'an inconclusive review leaves it to the gates' "$($r.code)|$($r.merged)" '0|True'
    Test-Case 'and says so' ($r.out -match 'the gates decide alone') 'True'

    # 8. A reviewer that changed the repository: nothing is trusted, nothing merged.
    $p = New-Project 'review-tamper' @{ review = $true } -Good
    $r = Invoke-Sequence $p @{ PK_REVIEWS = 'PASS'; PK_TAMPER = '1' }
    Test-Case 'a reviewer that wrote a file stops the sequence' "$($r.code)|$($r.merged)" '1|False'
    Test-Case 'and the stop says why' ($r.stop -match 'changed while the read-only reviewer ran') 'True'

    # 9. A target that opts out is not reviewed.
    $p = New-Project 'review-optout' @{ review = $true; autoSequence = @(@{ target = 'A.1'; review = $false }) } -Good
    $r = Invoke-Sequence $p @{ PK_REVIEWS = 'FAIL' }
    Test-Case 'an entry with review false is merged unreviewed' "$($r.calls -join ';')|$($r.merged)" 'run sonnet medium|True'

    # The reviewer is read-only by construction: the tools it is handed.
    Test-Case 'the reviewer gets no editing tool' ((Get-Content -LiteralPath $phasekit -Raw) -match "'--disallowedTools', 'Edit', 'Write'") 'True'
}
finally {
    Remove-Item -LiteralPath $root -Recurse -Force -ErrorAction SilentlyContinue
}

Write-Host ''
if ($fails -gt 0) { Write-Host "$fails failing" -ForegroundColor Red; exit 1 }
Write-Host 'all green.' -ForegroundColor Green
