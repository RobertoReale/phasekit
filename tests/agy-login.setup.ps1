<#
    Shared by models-agy-login.tests.ps1 and models-account-wait.tests.ps1 (PLAN.md 1.14): a
    runner started in a process of its own, the journal it writes, and an account directory's
    login changed while the run waits. Dot-sources models.setup.ps1.
#>
. (Join-Path $PSScriptRoot 'models.setup.ps1')

function Set-RunEnvironment($P, [hashtable] $Env) {
    # Invoke-Sequence's variables, for a runner this file starts itself. Returns what to restore.
    $vars = @{ PK_FAKE_DIR = $P.fake; PK_REVIEWS = ''; PK_AGY_REVIEWS = ''; PK_FIX_AT = ''; PK_AGY_LIMIT = ''; PK_CLAUDE_LIMIT = ''
               PK_CLAUDE_LIMIT_ACCOUNTS = ''; PK_CLAUDE_AUTH_ACCOUNTS = ''; PK_CLAUDE_LIMIT_KINDS = ''; PK_CLAUDE_LOGGED_OUT = ''; PK_AGY_MODELS = ''
               PK_CLAUDE_LIMIT_MODELS = ''; PK_CLAUDE_LIMIT_LOGINS = ''; PK_AGY_AUTH = ''; PK_AGY_AUTH_SECONDS = ''; PK_AGY_RESET = ''
               PHASEKIT_HOME = (Join-Path $P.repo 'home'); PHASEKIT_CLAUDE_HOME = (Join-Path $P.repo 'home' 'accounts'); CLAUDE_CONFIG_DIR = '' }
    foreach ($k in $Env.Keys) { $vars[$k] = $Env[$k] }
    $saved = @{}
    foreach ($k in $vars.Keys) { $saved[$k] = [Environment]::GetEnvironmentVariable($k); [Environment]::SetEnvironmentVariable($k, $vars[$k]) }
    return $saved
}

function Start-Runner($P, [hashtable] $Env) {
    # `phasekit auto` in a process of its own whose standard input stays open, as a console's
    # does, until the test closes it: a child that inherited it would wait on it.
    $saved = Set-RunEnvironment $P $Env
    try {
        $psi = [System.Diagnostics.ProcessStartInfo]::new((Get-Process -Id $PID).Path)
        foreach ($x in @('-NoProfile', '-File', $phasekit, 'auto', '-Config', (Join-Path $P.repo 'phasekit.json'))) { $psi.ArgumentList.Add($x) }
        $psi.UseShellExecute = $false
        $psi.RedirectStandardInput = $true
        $psi.RedirectStandardOutput = $true
        $psi.RedirectStandardError = $true
        $proc = [System.Diagnostics.Process]::Start($psi)
    }
    finally { foreach ($k in $saved.Keys) { [Environment]::SetEnvironmentVariable($k, $saved[$k]) } }
    return [pscustomobject]@{ proc = $proc; out = $proc.StandardOutput.ReadToEndAsync(); err = $proc.StandardError.ReadToEndAsync() }
}

function Get-Journal($P) {
    $f = Join-Path $P.repo 'logs' 'auto-progress.log'
    if (Test-Path -LiteralPath $f) { return (Get-Content -LiteralPath $f -Raw) }
    return ''
}

function Get-JournalSeconds([string] $Journal, [string] $From, [string] $To) {
    # Seconds between the first journal line matching -From and the first after it matching -To.
    $lines = @($Journal -split "`r?`n")
    $a = $null
    foreach ($l in $lines) {
        if ($l -notmatch '^(\d\d:\d\d:\d\d)  ') { continue }
        $t = [datetime]::ParseExact($Matches[1], 'HH:mm:ss', [cultureinfo]::InvariantCulture)
        if ($null -eq $a) { if ($l -match $From) { $a = $t } }
        elseif ($l -match $To) { return [int] ($t - $a).TotalSeconds }
    }
    return -1
}

function Set-Login($P, [string] $Account, [string] $Login) {
    $n = if ($Account -eq 'main') { '.claude' } else { ".claude-$Account" }
    Set-Content -LiteralPath (Join-Path $P.repo 'home' 'accounts' $n '.claude.json') -Value ('{ "oauthAccount": { "accountUuid": "' + $Login + '" } }')
}

function Start-Relogin($P, [string] $Account, [string] $Login) {
    # Logs -Account's directory into a subscription of its own once the run's wait has begun:
    # not before, or the switch would happen without a wait. Returns the job.
    $n = if ($Account -eq 'main') { '.claude' } else { ".claude-$Account" }
    return (Start-ThreadJob -ArgumentList (Join-Path $P.repo 'logs' 'auto-progress.log'), (Join-Path $P.repo 'home' 'accounts' $n '.claude.json'), $Login -ScriptBlock {
        param($journal, $file, $login)
        $until = (Get-Date).AddMinutes(4)
        while ((Get-Date) -lt $until) {
            if ((Test-Path -LiteralPath $journal) -and ((Get-Content -LiteralPath $journal -Raw) -match 'Usage limit reached\. Waiting')) {
                Start-Sleep -Seconds 2
                Set-Content -LiteralPath $file -Value ('{ "oauthAccount": { "accountUuid": "' + $login + '" } }')
                return (Get-Date)
            }
            Start-Sleep -Milliseconds 500
        }
    })
}

function Stop-Relogin($Job) {
    # When the login changed, or $null: a run that ended without a wait leaves the job waiting.
    if (Wait-Job -Job $Job -Timeout 5) { $t = Receive-Job -Job $Job } else { Stop-Job -Job $Job; $t = $null }
    Remove-Job -Job $Job -Force
    return $t
}
