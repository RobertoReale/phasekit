<#
    The reviewer, end to end: a FAIL sent back for a fix round, or to a person when there is
    none. Moved out of review.tests.ps1 unchanged.

        pwsh -NoProfile -File tests/review-verdict.tests.ps1
#>
. (Join-Path $PSScriptRoot 'review.setup.ps1')

try {
    Write-Host 'the loop, end to end: a rejection'

    # 5. Review FAIL, one round, then PASS on the second look.
    $p = New-Project 'review-fix' @{ review = $true; reviewModel = 'opus'; reviewEffort = 'high'; fixRounds = @('same') } -Good
    $r = Invoke-Sequence $p @{ PK_REVIEWS = 'FAIL,PASS' }
    Test-Case 'review: fail, fix, pass, merged' "$($r.code)|$($r.merged)" '0|True'
    Test-Case 'in that order' ($r.calls -join ';') 'run sonnet medium;review opus high;resume sonnet medium;review opus high'
    Test-Case 'the builder was given the findings' ($r.prompts -match 'An independent reviewer read your work') 'True'
    Test-Case 'the second review saw the builder''s answer' ($r.prompts -match 'Finding 1 was real') 'True'
    Test-Case 'the review logs are kept apart from the target''s' @(Get-ChildItem (Join-Path $p.repo 'logs') -Filter 'review-A.1-*.log').Count 2

    # 6. Review FAIL with no rounds: a person is asked.
    $p = New-Project 'review-stop' @{ review = $true } -Good
    $r = Invoke-Sequence $p @{ PK_REVIEWS = 'FAIL' }
    Test-Case 'review FAIL, no rounds: stopped' "$($r.code)|$($r.merged)" '1|False'
    Test-Case 'the stop note carries the findings' ($r.stop -match 'work\.txt:1 - the work is wrong') 'True'
}
finally {
    Remove-Item -LiteralPath $root -Recurse -Force -ErrorAction SilentlyContinue
}

Write-Host ''
if ($fails -gt 0) { Write-Host "$fails failing" -ForegroundColor Red; exit 1 }
Write-Host 'all green.' -ForegroundColor Green
