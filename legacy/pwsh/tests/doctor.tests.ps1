<#
    phasekit doctor, and the same checks at the start of phasekit auto ("preflight"): a model
    whose CLI is missing, an account that is logged out, an agy model that does not exist,
    found before anything runs unattended. The fakes answer `claude auth status` and
    `agy models`; nothing here reaches a real claude or agy, and -Live is never run.

        pwsh -NoProfile -File tests/doctor.tests.ps1
#>
. (Join-Path $PSScriptRoot 'models.setup.ps1')

function Invoke-DoctorCommand($P, [hashtable] $Env) {
    # The doctor as a person runs it, with the test's own accounts, never the machine's.
    $vars = @{ PK_FAKE_DIR = $P.fake; PK_CLAUDE_LOGGED_OUT = ''; PK_AGY_MODELS = ''; PK_AGY_AUTH = ''; PHASEKIT_HOME = (Join-Path $P.repo 'home')
               PHASEKIT_CLAUDE_HOME = (Join-Path $P.repo 'home' 'accounts'); CLAUDE_CONFIG_DIR = '' }
    foreach ($k in $Env.Keys) { $vars[$k] = $Env[$k] }
    $saved = @{}
    foreach ($k in $vars.Keys) { $saved[$k] = [Environment]::GetEnvironmentVariable($k); [Environment]::SetEnvironmentVariable($k, $vars[$k]) }
    try { $out = & pwsh -NoProfile -File $phasekit doctor -Config (Join-Path $P.repo 'phasekit.json') 2>&1; $code = $LASTEXITCODE }
    finally { foreach ($k in $saved.Keys) { [Environment]::SetEnvironmentVariable($k, $saved[$k]) } }
    $calls = Join-Path $P.fake 'calls.txt'
    return [pscustomobject]@{ code = $code; out = ($out -join "`n"); called = (Test-Path $calls) }
}

try {
    Write-Host 'phasekit doctor'

    # Everything in order: two accounts logged in, an agy fallback agy has.
    $p = New-Project 'healthy' @{ switchAccounts = $true; limitFallback = @('agy:claude-opus-fake') } -Good
    Add-Accounts $p
    $r = Invoke-DoctorCommand $p @{}
    # (The test plan's one lint warning is the only thing it reports.)
    Test-Case 'all in order: exit 0, ready, no account or model named' "$($r.code)|$($r.out -match 'Ready:')|$($r.out -match 'account|agy|ERROR')" '0|True|False'
    Test-Case 'and no agent was run for it' $r.called 'False'

    # An agy model the account does not have: an error, with the command that lists them.
    $p = New-Project 'missing-agy' @{ limitFallback = @('agy:no-such-model') } -Good
    $r = Invoke-DoctorCommand $p @{}
    Test-Case 'a missing agy model: exit 1' $r.code 1
    Test-Case 'named, with the setting that names it' ($r.out -match "ERROR\s+limitFallback\s+'agy:no-such-model': agy has no model 'no-such-model'") 'True'
    Test-Case 'and how to fix it' ($r.out -match 'fix: agy models') 'True'
    $r = Invoke-DoctorCommand $p @{ PK_AGY_MODELS = 'gemini-fake,no-such-model' }
    Test-Case 'the same model, listed by agy: exit 0' $r.code 0

    # agy's Google login is gone (its own log does not say "authenticated successfully"). As
    # the only limitFallback, an error: a spent Claude allowance would have nowhere to go.
    $p = New-Project 'agy-out-only' @{ limitFallback = @('agy:claude-opus-fake') } -Good
    $r = Invoke-DoctorCommand $p @{ PK_AGY_AUTH = '1' }
    Test-Case 'agy logged out, the only fallback: exit 1' "$($r.code)|$($r.out -match 'ERROR\s+agy\s+is not logged in')|$($r.out -match 'agy is the only limitFallback')" '1|True|True'
    Test-Case 'and how to log in' ($r.out -match 'fix: run\s+agy\s+in a terminal, then log in') 'True'
    $p = New-Project 'agy-out-more' @{ limitFallback = @('agy:claude-opus-fake', 'haiku') } -Good
    $r = Invoke-DoctorCommand $p @{ PK_AGY_AUTH = '1' }
    Test-Case 'with haiku after it: a warning, exit 0' "$($r.code)|$($r.out -match 'WARNING\s+agy\s+is not logged in')|$($r.out -match 'only limitFallback')" '0|True|False'

    # Two account directories logged into one subscription share one allowance.
    $p = New-Project 'same-login' @{ switchAccounts = $true } -Good
    Add-Accounts $p
    foreach ($n in @('.claude', '.claude-b')) {
        Set-Content -LiteralPath (Join-Path $p.repo 'home' 'accounts' $n '.claude.json') -Value '{ "oauthAccount": { "accountUuid": "one-login" } }'
    }
    $r = Invoke-DoctorCommand $p @{}
    Test-Case 'two accounts, one login: a warning, exit 0' "$($r.code)|$($r.out -match 'WARNING\s+accounts main and b\s+hold the same Claude login')" '0|True'
    Test-Case 'with how to log one of them in' ($r.out -match "fix: log one of them into its own subscription") 'True'

    # A logged-out account while another works: a warning, the sequence can start.
    $p = New-Project 'one-out' @{ switchAccounts = $true } -Good
    Add-Accounts $p
    $r = Invoke-DoctorCommand $p @{ PK_CLAUDE_LOGGED_OUT = '.claude-b' }
    Test-Case 'one account logged out of two: exit 0' $r.code 0
    Test-Case 'a warning names it, and how to log in' "$($r.out -match 'WARNING\s+account b\s+is not logged in')|$($r.out -match 'claude auth login')" 'True|True'
    Test-Case 'the other is not named' ($r.out -match 'account main') 'False'

    # Every account logged out: nothing could run.
    $r = Invoke-DoctorCommand $p @{ PK_CLAUDE_LOGGED_OUT = '.claude,.claude-b' }
    Test-Case 'every account logged out: exit 1' "$($r.code)|$($r.out -match 'ERROR\s+account main')|$($r.out -match 'ERROR\s+account b')" '1|True|True'

    # Without switchAccounts only the account in use counts, and logged out it is an error.
    $p = New-Project 'single-out' @{} -Good
    $r = Invoke-DoctorCommand $p @{ PK_CLAUDE_LOGGED_OUT = '.claude' }
    Test-Case 'the one account logged out: exit 1' "$($r.code)|$($r.out -match 'is not logged in, and sonnet run under it')" '1|True'

    # A model that is not a model name, and a gate that runs in a directory that is not there.
    $p = New-Project 'bad-names' @{ gates = @(@{ name = 'web'; cwd = 'web'; run = 'echo ok' }); autoSequence = @(@{ target = 'A.1'; model = 'opus 4' }) } -Good
    $r = Invoke-DoctorCommand $p @{}
    Test-Case 'an entry''s model that does not parse: an error' ($r.out -match "ERROR\s+autoSequence A\.1\s+'opus 4' is not a model name") 'True'
    Test-Case 'a gate''s missing cwd: a warning' ($r.out -match "WARNING\s+gate 'web'\s+runs in web") 'True'

    Write-Host 'phasekit auto: the pre-flight'

    # An error: auto refuses to start, before any agent runs, saying how to fix it.
    $p = New-Project 'auto-error' @{ limitFallback = @('agy:no-such-model') } -Good
    $r = Invoke-Sequence $p @{}
    $stop = Join-Path $p.repo 'logs' 'auto-stopped.txt'
    $note = if (Test-Path $stop) { Get-Content -LiteralPath $stop -Raw } else { '' }
    Test-Case 'an error: auto refuses to start' "$($r.code)|$($r.merged)" '1|False'
    Test-Case 'without running any agent' $r.calls.Count 0
    Test-Case 'the stop note says what and how to fix it' "$($note -match 'no-such-model')|$($note -match 'agy models')|$($note -match 'phasekit doctor')" 'True|True|True'

    # "preflight": false skips the check, and the same project starts.
    $p = New-Project 'auto-off' @{ limitFallback = @('agy:no-such-model'); preflight = $false } -Good
    $r = Invoke-Sequence $p @{}
    Test-Case '"preflight": false: the same project runs' "$($r.code)|$($r.merged)" '0|True'

    # A warning: printed, and the sequence starts and finishes.
    $p = New-Project 'auto-warning' @{ switchAccounts = $true } -Good
    Add-Accounts $p
    $r = Invoke-Sequence $p @{ PK_CLAUDE_LOGGED_OUT = '.claude-b' }
    Test-Case 'a warning: auto starts and merges' "$($r.code)|$($r.merged)" '0|True'
    Test-Case 'after printing it' ($r.out -match 'account b\s+is not logged in') 'True'
    Test-Case 'the target ran' ($r.calls -join ';') 'run sonnet medium'
}
finally {
    $env:PATH = $savedPath
    Remove-Item -LiteralPath $root -Recurse -Force -ErrorAction SilentlyContinue
}

Write-Host ''
if ($fails -gt 0) { Write-Host "$fails failing" -ForegroundColor Red; exit 1 }
Write-Host 'all green.' -ForegroundColor Green
