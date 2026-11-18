<#
    Choosing the model, end to end: an expired login is named as such, not taken for a limit.
    Moved out of models.tests.ps1 unchanged.

        pwsh -NoProfile -File tests/models-login.tests.ps1
#>
. (Join-Path $PSScriptRoot 'models.setup.ps1')

try {
    Write-Host 'the loop, end to end: an expired login'

    # 2e. What happened on 2026-11-16: one account spent, the other's login expired. The
    #     expired login is said as such, written down, and the fallback carries on.
    $p = New-Project 'expired-login' @{ switchAccounts = $true; limitFallback = @('agy:claude-opus-fake') } -Good
    Add-Accounts $p
    $r = Invoke-Sequence $p @{ PK_CLAUDE_LIMIT_ACCOUNTS = '.claude'; PK_CLAUDE_AUTH_ACCOUNTS = '.claude-b' }
    Test-Case 'a spent account, then an expired login: the fallback' "$($r.code)|$($r.merged)" '0|True'
    Test-Case 'one try per account, then agy' ($r.calls -join ';') 'run sonnet medium;resume sonnet medium;agy-fresh claude-opus-fake '
    Test-Case 'the expired login is named, not called a limit' ($r.out -match 'login has expired') 'True'
    Test-Case 'and kept away from the next switch' ($r.limits -match '"b"') 'True'

    # 2f. An expired login with nowhere to go stops at once, saying how to log in - no
    #     retries, no wait for a reset that would not help.
    $p = New-Project 'login-only' @{} -Good
    Add-Accounts $p
    $r = Invoke-Sequence $p @{ PK_CLAUDE_AUTH_ACCOUNTS = '.claude' }
    Test-Case 'an expired login alone stops the run' ($r.calls -join ';') 'run sonnet medium'
    Test-Case 'and says how to log in' ($r.out -match '/login') 'True'
}
finally {
    $env:PATH = $savedPath
    Remove-Item -LiteralPath $root -Recurse -Force -ErrorAction SilentlyContinue
}

Write-Host ''
if ($fails -gt 0) { Write-Host "$fails failing" -ForegroundColor Red; exit 1 }
Write-Host 'all green.' -ForegroundColor Green
