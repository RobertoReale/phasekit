<#
    Choosing the model, end to end: switchAccounts moves a spent account's work to the other
    account, and only then to limitFallback. Moved out of models.tests.ps1 unchanged.

        pwsh -NoProfile -File tests/models-accounts.tests.ps1
#>
. (Join-Path $PSScriptRoot 'models.setup.ps1')

try {
    Write-Host 'the loop, end to end: switchAccounts'

    # 2b. switchAccounts: the other Claude account first, in the same conversation.
    $p = New-Project 'switch' @{ switchAccounts = $true; limitFallback = @('agy:claude-opus-fake') } -Good
    Add-Accounts $p
    $r = Invoke-Sequence $p @{ PK_CLAUDE_LIMIT_ACCOUNTS = '.claude' }
    Test-Case 'a spent account hands over to the other one' "$($r.code)|$($r.merged)" '0|True'
    Test-Case 'same model, same conversation, no fallback' ($r.calls -join ';') 'run sonnet medium;resume sonnet medium'
    Test-Case 'main first, then b' ($r.accounts -join ',') '.claude,.claude-b'
    Test-Case 'the spent account is written down' ($r.limits -match '"main"') 'True'
    Test-Case 'and the run says why' ($r.out -match 'Carrying on now under account b') 'True'
    $logText = (Get-ChildItem -Path (Join-Path $p.repo 'logs') -Filter 'phase-*.log' | Get-Content -Raw) -join "`n"
    Test-Case 'each attempt names its account in the log' (($logText -match '\[phasekit\] account main') -and ($logText -match '\[phasekit\] account b')) 'True'

    # 2c. Every account spent: then, and only then, limitFallback.
    $p = New-Project 'switch-all' @{ switchAccounts = $true; limitFallback = @('agy:claude-opus-fake') } -Good
    Add-Accounts $p
    $r = Invoke-Sequence $p @{ PK_CLAUDE_LIMIT_ACCOUNTS = '.claude,.claude-b' }
    Test-Case 'all accounts spent: on to the fallback' "$($r.code)|$($r.merged)" '0|True'
    Test-Case 'each account once, then agy' ($r.calls -join ';') 'run sonnet medium;resume sonnet medium;agy-fresh claude-opus-fake '
    Test-Case 'both are written down' (($r.limits -match '"main"') -and ($r.limits -match '"b"')) 'True'

    # 2d. switchAccounts off: two accounts, but straight to the fallback, as before.
    $p = New-Project 'no-switch' @{ limitFallback = @('agy:claude-opus-fake') } -Good
    Add-Accounts $p
    $r = Invoke-Sequence $p @{ PK_CLAUDE_LIMIT_ACCOUNTS = '.claude' }
    Test-Case 'without switchAccounts the accounts are left alone' ($r.calls -join ';') 'run sonnet medium;agy-fresh claude-opus-fake '
}
finally {
    $env:PATH = $savedPath
    Remove-Item -LiteralPath $root -Recurse -Force -ErrorAction SilentlyContinue
}

Write-Host ''
if ($fails -gt 0) { Write-Host "$fails failing" -ForegroundColor Red; exit 1 }
Write-Host 'all green.' -ForegroundColor Green
