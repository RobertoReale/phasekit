<#
    A fallback CLI whose login is gone never stalls the run (PLAN.md 1.14). With the fake agy
    answering as agy 1.5.12 did on 2026-11-20 (an OAuth URL, a wait for a code, "authentication
    failed or timed out"): the fallback is skipped and the run goes on with the next one;
    agy's "Resets in 4h34m50s" sets the wait; and agy is started with its standard input
    closed. The way back to Claude, and its wait ending on another account's login, are in
    models-account-wait.tests.ps1.

        pwsh -NoProfile -File tests/models-agy-login.tests.ps1
#>
. (Join-Path $PSScriptRoot 'agy-login.setup.ps1')

try {
    Write-Host 'a lost agy login, then the next fallback'

    # Claude's sonnet is spent; agy's login is gone; haiku is next. The second agy model is
    # skipped without a call: the login is agy's, not one model's.
    $p = New-Project 'agy-login-next' @{ limitFallback = @('agy:claude-opus-fake', 'agy:gemini-fake', 'haiku') } -Good
    $r = Invoke-Sequence $p @{ PK_CLAUDE_LIMIT_MODELS = 'sonnet'; PK_AGY_AUTH = '1'; PK_AGY_AUTH_SECONDS = '1' }
    Test-Case 'the run goes on and lands' "$($r.code)|$($r.merged)" '0|True'
    Test-Case 'claude, agy once, then haiku' ($r.calls -join ';') 'run sonnet medium;agy-fresh claude-opus-fake ;run haiku medium'
    $said = [regex]::Matches($r.journal, 'agy. login is gone').Count
    $how = $r.journal -match 'run  agy  in a terminal, then log in'
    Test-Case 'one journal line says the login is gone, and how to log in' "$said|$how" '1|True'
    Test-Case 'the other agy model is skipped, said in the journal' ($r.journal -match 'skipping agy:gemini-fake in limitFallback - its login is gone') 'True'
    Test-Case 'the hand-over says why' ($r.journal -match 'login gone on agy:claude-opus-fake - handing over to haiku') 'True'
    Test-Case 'haiku is told why it takes over' ($r.prompts -match "that CLI's login is gone") 'True'
    $gap = Get-JournalSeconds $r.journal 'agy\) login is gone' 'handing over to haiku'
    Test-Case 'and it goes on within a minute' ($gap -ge 0 -and $gap -lt 60) 'True'

    Write-Host 'a quota with a reset time'

    # agy says when its quota comes back; the wait is until then, not the fixed 20 minutes.
    # The runner is stopped once its wait is in the journal: four and a half hours are not.
    $p = New-Project 'agy-reset' @{ limitFallback = @('agy:claude-opus-fake') } -Good
    $run = Start-Runner $p @{ PK_CLAUDE_LIMIT = '1'; PK_AGY_LIMIT = '1'; PK_AGY_RESET = '4h34m50s' }
    $journal = ''
    $until = (Get-Date).AddMinutes(3)
    while ((Get-Date) -lt $until -and -not $run.proc.HasExited) {
        $journal = Get-Journal $p
        if ($journal -match 'Waiting \d+ min') { break }
        Start-Sleep -Milliseconds 500
    }
    $alive = -not $run.proc.HasExited
    Stop-ProcessTree -Id $run.proc.Id
    $null = $run.proc.WaitForExit(30000)
    Test-Case 'the runner was waiting, not stopped' $alive 'True'
    Test-Case 'the wait is the announced reset, in the journal' ($journal -match 'A\.1 : Usage limit reached\. Waiting 277 min \(until the announced reset\), resuming at ~\d\d:\d\d') 'True'
    $log = @(Get-ChildItem -LiteralPath (Join-Path $p.repo 'logs') -Filter 'phase-A.1-*.log' | Sort-Object LastWriteTime | Select-Object -Last 1)
    $logText = if ($log) { Get-Content -LiteralPath $log[0].FullName -Raw } else { '' }
    Test-Case 'and in the log' ($logText -match '\[phasekit\] Usage limit reached\. Waiting 277 min \(until the announced reset\)') 'True'

    Write-Host 'agy with its standard input closed'

    # The Python fake agy through its .cmd (or sh) shim, a process of its own, under a runner
    # whose own standard input is open: what agy finds there is what phasekit gave it.
    $shim = Join-Path $root 'agy-stdin'
    New-Item -ItemType Directory -Path $shim -Force | Out-Null
    $fakes = Join-Path $PSScriptRoot 'fakes'
    $files = if ($IsWindows) { @('agy.cmd', 'agy.py', '_fake.py') } else { @('agy', 'agy.py', '_fake.py') }
    foreach ($f in $files) { Copy-Item -LiteralPath (Join-Path $fakes $f) -Destination $shim }
    $p = New-Project 'agy-stdin' @{ limitFallback = @('agy:claude-opus-fake', 'haiku') } -Good
    $env:PATH = $shim + $sep + $env:PATH
    try {
        $run = Start-Runner $p @{ PK_CLAUDE_LIMIT_MODELS = 'sonnet'; PK_AGY_AUTH = '1'; PK_AGY_AUTH_SECONDS = '5' }
        $ended = $run.proc.WaitForExit(240000)
        if (-not $ended) { Stop-ProcessTree -Id $run.proc.Id }
        $run.proc.StandardInput.Close()
    }
    finally { $env:PATH = $savedPath; $env:PATH = $fakeAgy + $sep + $fakeClaude + $sep + $env:PATH }
    $stdin = Join-Path $p.fake 'stdin.txt'
    Test-Case 'the run ended by itself and landed' "$ended|$($run.proc.ExitCode)|$([bool] (git -C $p.repo log main --oneline | Select-String 'Merge branch'))" 'True|0|True'
    Test-Case 'agy found its standard input closed' $(if (Test-Path $stdin) { (Get-Content -LiteralPath $stdin -Raw).Trim() } else { '(not called)' }) 'eof'
}
finally {
    $env:PATH = $savedPath
    Remove-Item -LiteralPath $root -Recurse -Force -ErrorAction SilentlyContinue
}

Write-Host ''
if ($fails -gt 0) { Write-Host "$fails failing" -ForegroundColor Red; exit 1 }
Write-Host 'all green.' -ForegroundColor Green
