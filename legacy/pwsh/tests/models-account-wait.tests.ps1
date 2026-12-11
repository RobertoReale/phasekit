<#
    A wait on a spent Claude account ends when another account becomes usable (PLAN.md 1.14).
    agy is the only fallback and its login is gone, so the target goes back to Claude and waits
    for its reset; an account directory then gets a login of its own, and within a minute the
    wait sees it, without anyone typing `phasekit account`. Fakes only.

        pwsh -NoProfile -File tests/models-account-wait.tests.ps1
#>
. (Join-Path $PSScriptRoot 'agy-login.setup.ps1')

try {
    Write-Host 'a lost agy login with no fallback left: back to Claude, which waits for its reset'

    # 2026-11-21: main and b held the same login, so both were spent. agy is the only fallback,
    # and its login is gone: the target goes back to sonnet and waits. b's directory then gets a
    # login of its own, and the wait ends on that, without anyone typing `phasekit account b`.
    $p = New-Project 'agy-login-home' @{ switchAccounts = $true; limitFallback = @('agy:claude-opus-fake'); preflight = $false } -Good
    Add-Accounts $p
    Set-Login $p 'main' 'shared-login'
    Set-Login $p 'b' 'shared-login'
    Set-Content -LiteralPath (Join-Path $p.repo 'home' 'account') -Value 'main'
    $relog = Start-Relogin $p 'b' 'b-own-login'
    $r = Invoke-Sequence $p @{ PK_CLAUDE_LIMIT_LOGINS = 'shared-login'; PK_AGY_AUTH = '1'; PK_AGY_AUTH_SECONDS = '1' }
    $relogged = Stop-Relogin $relog
    Test-Case 'the run goes on and lands' "$($r.code)|$($r.merged)" '0|True'
    Test-Case 'main, b, agy, b again, then b with its own login' ($r.calls -join ';') 'run sonnet medium;resume sonnet medium;agy-fresh claude-opus-fake ;resume sonnet medium;resume sonnet medium'
    Test-Case 'the accounts, in order' ($r.accounts -join ';') '.claude;.claude-b;.claude-b;.claude-b'
    Test-Case 'back to sonnet, said in the journal' ($r.journal -match 'no model left in limitFallback - back to sonnet/medium, waiting for its reset') 'True'
    Test-Case 'the wait is in the journal, with its end' ($r.journal -match 'A\.1 : Usage limit reached\. Waiting \d+ min .*resuming at ~\d\d:\d\d') 'True'
    Test-Case 'the wait ends on the new login, said in the journal' ($r.journal -match 'account b holds another login - the wait ends|account b is usable again') 'True'
    Test-Case 'the login changed during the wait' ($null -ne $relogged) 'True'

    Write-Host 'the login comes back on another account than the one waited on'

    # The same, with main getting the login: not the account waited on, so only a look at
    # every account sees it. The wait switches to main.
    $p = New-Project 'agy-login-other' @{ switchAccounts = $true; limitFallback = @('agy:claude-opus-fake'); preflight = $false } -Good
    Add-Accounts $p
    Set-Login $p 'main' 'shared-login'
    Set-Login $p 'b' 'shared-login'
    Set-Content -LiteralPath (Join-Path $p.repo 'home' 'account') -Value 'main'
    $relog = Start-Relogin $p 'main' 'main-own-login'
    $r = Invoke-Sequence $p @{ PK_CLAUDE_LIMIT_LOGINS = 'shared-login'; PK_AGY_AUTH = '1'; PK_AGY_AUTH_SECONDS = '1' }
    $relogged = Stop-Relogin $relog
    Test-Case 'the run goes on and lands' "$($r.code)|$($r.merged)" '0|True'
    Test-Case 'the last call ran under main' (@($r.accounts)[-1]) '.claude'
    Test-Case 'the journal says the wait switched to main' ($r.journal -match 'account main is usable again - switched to it, the wait on b ends') 'True'
    $gap = Get-JournalSeconds $r.journal 'Usage limit reached\. Waiting' 'account main is usable again'
    Test-Case 'within a minute of the new login' ($gap -ge 0 -and $gap -lt 65) 'True'
}
finally {
    $env:PATH = $savedPath
    Remove-Item -LiteralPath $root -Recurse -Force -ErrorAction SilentlyContinue
}

Write-Host ''
if ($fails -gt 0) { Write-Host "$fails failing" -ForegroundColor Red; exit 1 }
Write-Host 'all green.' -ForegroundColor Green
