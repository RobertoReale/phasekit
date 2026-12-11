<#
    The stall guard: an agent that stops writing is stopped and resumed, one that keeps
    talking is left alone, and Antigravity idling on background tasks is caught sooner.
    The fake agent here is a real child process, because that is what the guard stops.

        pwsh -NoProfile -File tests/stall.tests.ps1
#>
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot '..' 'lib' 'PhaseKit.ps1')

$fails = 0
function Test-Case($name, $got, $expected) {
    $ok = "$got" -eq "$expected"
    if (-not $ok) { $script:fails++ }
    $mark = if ($ok) { 'ok  ' } else { 'FAIL' }
    $colour = if ($ok) { 'Green' } else { 'Red' }
    Write-Host ("  {0}  {1,-58} -> {2,-8} (expected {3})" -f $mark, $name, $got, $expected) -ForegroundColor $colour
}

$root = Join-Path ([IO.Path]::GetTempPath()) ('phasekit-stall-test-' + [guid]::NewGuid().ToString('N'))
$bin = Join-Path $root 'bin'
New-Item -ItemType Directory -Path $bin -Force | Out-Null
$savedPath = $env:PATH
$savedMode = $env:PK_STALL_MODE
$savedTalk = $env:PK_STALL_TALK

# A claude that is a process of its own. PK_STALL_MODE says what it does:
#   hang      the init line, then nothing for five minutes
#   talk      a line a second for PK_STALL_TALK seconds (six by default), then a clean end
#   idle      Antigravity's idle line, then nothing
#   once      hang on the first call, end cleanly on the next (counted in calls.txt)
#   work      for a sequence: on the first run write down the runner's console hosts in
#             hosts.txt and hang; on the next, say whether they are alive and do task A.1
#   killhost  for a sequence: on the first run stop the runner's console hosts, the way
#             the guard used to, and hang
# The two sequence modes act on the temporary repository PK_STALL_REPO names and nothing
# else: every git command is  git -C  on it, and the runner whose console hosts they look
# at is the pid in that repository's runner mark, and only once its command line names
# that repository. A runner found any other way - walking up from this process - can be
# the one running this suite, and stopping its console host kills it (2026-11-19).
@'
# `claude auth status` (the pre-flight) is not a run: logged in, and nothing counted.
if ($args -contains 'auth') { exit 0 }
$calls = Join-Path $PSScriptRoot 'calls.txt'
Add-Content -LiteralPath $calls -Value 'call'
$n = @(Get-Content -LiteralPath $calls).Count
$hostsFile = Join-Path $PSScriptRoot 'hosts.txt'
$repo = $env:PK_STALL_REPO
function Assert-TempRepo {
    $temp = [IO.Path]::GetFullPath([IO.Path]::GetTempPath())
    if (-not $repo -or -not ([IO.Path]::GetFullPath($repo)).StartsWith($temp, [StringComparison]::OrdinalIgnoreCase) -or
        -not (Test-Path -LiteralPath (Join-Path $repo 'phasekit.json'))) {
        Add-Content -LiteralPath $hostsFile -Value "refused repo '$repo'"
        exit 3
    }
}
function Get-RunnerHosts {
    Assert-TempRepo
    $markFile = Join-Path $repo 'logs' 'auto-running.json'
    $runner = 0
    try { $runner = [int] (Get-Content -LiteralPath $markFile -Raw | ConvertFrom-Json).pid } catch { }
    # Win32_Process is Windows' alone: elsewhere ps gives the command line, unshortened.
    $proc = $null
    $line = ''
    if ($runner -gt 0 -and $IsWindows) {
        $proc = Get-CimInstance Win32_Process -Filter "ProcessId=$runner" -ErrorAction SilentlyContinue
        if ($proc) { $line = [string] $proc.CommandLine }
    }
    elseif ($runner -gt 0) { $line = (@(ps -ww -o args= -p $runner 2>$null) -join ' ') }
    if (-not $line -or $line.IndexOf($repo, [StringComparison]::OrdinalIgnoreCase) -lt 0) {
        Add-Content -LiteralPath $hostsFile -Value "refused runner $runner"
        return @()
    }
    Add-Content -LiteralPath $hostsFile -Value "runner $runner"
    if (-not $IsWindows) { return @() }
    # Younger than the runner, or the pid of a host that is gone was reused.
    return @(Get-CimInstance Win32_Process -Filter "ParentProcessId=$runner" |
        Where-Object { $_.Name -in @('conhost.exe', 'OpenConsole.exe') -and $_.CreationDate -ge $proc.CreationDate } |
        ForEach-Object { [int] $_.ProcessId })
}
'{"type":"system","subtype":"init","session_id":"s1","cwd":"."}'
switch ($env:PK_STALL_MODE) {
    'talk' { 1..$(if ($env:PK_STALL_TALK) { [int] $env:PK_STALL_TALK } else { 6 }) | ForEach-Object { Start-Sleep -Seconds 1; '{"type":"system","subtype":"status","status":"working"}' } }
    'idle' { 'root agent idle; waiting for 2 background task(s) to finish'; Start-Sleep -Seconds 300 }
    'once' { if ($n -eq 1) { Start-Sleep -Seconds 300 } }
    'work' {
        Assert-TempRepo
        if ($n -eq 1) {
            foreach ($h in Get-RunnerHosts) { Add-Content -LiteralPath $hostsFile -Value "host $h" }
            Start-Sleep -Seconds 300
            exit 1
        }
        foreach ($line in @(Get-Content -LiteralPath $hostsFile -ErrorAction SilentlyContinue)) {
            if ($line -match '^host (\d+)$') {
                Add-Content -LiteralPath $hostsFile -Value "alive $($Matches[1]) $([bool] (Get-Process -Id ([int] $Matches[1]) -ErrorAction SilentlyContinue))"
            }
        }
        Set-Content -LiteralPath (Join-Path $repo 'work.txt') -Value 'work'
        $planFile = Join-Path $repo 'PLAN.md'
        $plan = Get-Content -LiteralPath $planFile -Raw
        Set-Content -LiteralPath $planFile -Value ($plan -replace '- \[ \] A\.1', '- [x] A.1') -NoNewline
        git -C $repo add -A 2>&1 | Out-Null
        git -C $repo commit -q -m 'feat: A.1' 2>&1 | Out-Null
    }
    'killhost' {
        Assert-TempRepo
        if ($n -eq 1) {
            foreach ($h in Get-RunnerHosts) {
                Add-Content -LiteralPath $hostsFile -Value "killed $h"
                Stop-Process -Id $h -Force -ErrorAction SilentlyContinue
            }
            Start-Sleep -Seconds 300
            exit 1
        }
    }
    default { Start-Sleep -Seconds 300 }
}
'{"type":"result","subtype":"success","result":"done","session_id":"s1"}'
exit 0
'@ | Set-Content -LiteralPath (Join-Path $bin 'agent.ps1')
if ($IsWindows) {
    Set-Content -LiteralPath (Join-Path $bin 'claude.cmd') -Value "@pwsh -NoProfile -File `"%~dp0agent.ps1`" %*"
} else {
    $sh = Join-Path $bin 'claude'
    Set-Content -LiteralPath $sh -Value "#!/bin/sh`nexec pwsh -NoProfile -File `"`$(dirname `"`$0`")/agent.ps1`" `"`$@`"`n" -NoNewline
    & chmod +x $sh
}
$env:PATH = $bin + [IO.Path]::PathSeparator + $env:PATH

function Invoke-Fake([string] $Mode, [double] $Minutes, [int] $Talk = 6) {
    $env:PK_STALL_MODE = $Mode
    $env:PK_STALL_TALK = $Talk
    Remove-Item -LiteralPath (Join-Path $bin 'calls.txt') -ErrorAction SilentlyContinue
    $log = Join-Path $root "$Mode-$([guid]::NewGuid().ToString('N').Substring(0, 6)).log"
    $script:StallMinutes = $Minutes
    $started = Get-Date
    $code = Invoke-Agent -ClaudeArgs @('-p', 'go', '--model', 'sonnet') -LogPath $log -SessionFile (Join-Path $root 'session') 6>$null
    return [pscustomobject]@{
        code = $code; seconds = ((Get-Date) - $started).TotalSeconds; stalled = $script:LastAgentStalled
        log = $(if (Test-Path $log) { Get-Content -LiteralPath $log -Raw } else { '' })
    }
}

try {
    Write-Host 'an agent that stops writing'
    $r = Invoke-Fake 'hang' 0.05
    Test-Case 'is stopped, not waited for' ($r.seconds -lt 60) 'True'
    Test-Case 'and the run says it was stuck' $r.stalled 'True'
    Test-Case 'a stopped agent is not a success' ($r.code -ne 0) 'True'
    Test-Case 'the log says why' ($r.log -match 'the agent was stuck') 'True'

    # The limits an agent must stay under leave room for starting it: the guard counts from the
    # launch, and on a loaded machine (the whole suite in parallel) starting the fake's pwsh
    # alone can take longer than 3 s. Those that must trip keep a short limit: a slow machine
    # only makes the silence longer. tests/contract uses the same margins.
    Write-Host 'an agent that keeps talking'
    # 30 s of a line a second against a 15 s limit: the talk outlasts the limit.
    $r = Invoke-Fake 'talk' 0.25 -Talk 30
    Test-Case 'is left alone' "$($r.code)|$($r.stalled)" '0|False'

    Write-Host 'Antigravity idling on background tasks'
    # 60 s, a fifth of it 12 s: caught well short of the minute, on a loaded machine too.
    $r = Invoke-Fake 'idle' 1
    Test-Case 'is caught in a fifth of the time' ($r.stalled -and $r.seconds -lt 40) 'True'

    Write-Host 'the guard off'
    $r = Invoke-Fake 'talk' 0
    Test-Case 'stallMinutes 0 runs the agent as before' "$($r.code)|$($r.stalled)" '0|False'

    Write-Host 'a stall, then a resume in the same conversation'
    $env:PK_STALL_MODE = 'once'
    Remove-Item -LiteralPath (Join-Path $bin 'calls.txt') -ErrorAction SilentlyContinue
    $log = Join-Path $root 'once.log'
    $script:SessionId = 's1'
    $script:ContinuePrompt = 'carry on'
    # 15 s: the resume has to start and end inside it.
    $cfg = [pscustomobject]@{ maxRetries = 2; maxContextRestarts = 2; waitMinutes = 1; stallMinutes = 0.25; agyCredits = $false
                              switchAccounts = $false; limitFallback = @() }
    $code = Invoke-AgentWithLimitRetry -Config $cfg -Phase 'X' -FirstArgs @('-p', 'go', '--model', 'sonnet') `
        -LogPath $log -SessionFile (Join-Path $root 'session') -Common @('--model', 'sonnet') 6>$null
    Test-Case 'the resumed run ends cleanly' $code 0
    Test-Case 'two calls: the stuck one and the resume' (@(Get-Content -LiteralPath (Join-Path $bin 'calls.txt')).Count) 2
    Test-Case 'the log says it resumed' ((Get-Content -LiteralPath $log -Raw) -match 'Resuming the same conversation after the stall') 'True'

    Write-Host 'what the guard stops: the agent, nothing else of the runner'
    $t0 = [datetime] '2026-11-19 10:00'
    $row = { param($id, $parent, $name, $seconds) [pscustomobject]@{ Id = $id; ParentId = $parent; Name = $name; StartTime = $t0.AddSeconds($seconds) } }
    $table = @(
        & $row 100 1 'pwsh' -600            # the runner
        & $row 101 100 'conhost' -599       # its console host, there from the start
        & $row 102 100 'OpenConsole.exe' 5  # a console host, even one that came later
        & $row 103 100 'pwsh' -60           # a child from before the launch (keeping awake, say)
        & $row 104 100 'cmd' 1              # the agent: claude.cmd
        & $row 105 104 'pwsh' 1             # under the agent, stopped with its tree
        & $row 106 7 'node' 2               # somebody else's
    )
    Test-Case 'only the child started at or after the launch' ((Select-AgentProcess -RunnerPid 100 -Since $t0 -Processes $table) -join ',') '104'
    Test-Case 'never the runner itself' ((Select-AgentProcess -RunnerPid 100 -Since $t0 -Processes @(& $row 100 100 'pwsh' 3)) -join ',') ''
    Test-Case 'nothing launched, nothing stopped' ((Select-AgentProcess -RunnerPid 100 -Since $t0.AddSeconds(10) -Processes $table) -join ',') ''

    # For real: a child of this process from before the agent was launched is left alone.
    $pwsh = (Get-Process -Id $PID).Path
    $sleeperArgs = @('-NoProfile', '-Command', 'Start-Sleep 120')
    $sleeper = if ($IsWindows) { Start-Process -FilePath $pwsh -ArgumentList $sleeperArgs -PassThru -WindowStyle Hidden }
               else { Start-Process -FilePath $pwsh -ArgumentList $sleeperArgs -PassThru }
    Start-Sleep -Milliseconds 300
    $r = Invoke-Fake 'hang' 0.05
    Test-Case 'the silent agent is stopped' $r.stalled 'True'
    Test-Case 'an older child of the runner survives the guard' ([bool] (Get-Process -Id $sleeper.Id -ErrorAction SilentlyContinue)) 'True'
    Stop-ProcessTree -Id $sleeper.Id

    Write-Host 'an exception after the agent started'
    $pre = Get-RunFailureStop -Target 'A.1' -Message 'the working tree is dirty' -AgentLaunched $false
    Test-Case 'before the launch, it could not start' ($pre.why -like 'A.1 could not start: *') 'True'
    Test-Case 'with the dirty-tree advice' ($pre.next -match 'dirty') 'True'
    $mid = Get-RunFailureStop -Target 'A.1' -Message 'boom in the middle' -AgentLaunched $true
    Test-Case 'after it, the note is not the "could not start" one' ($mid.why -match 'could not start') 'False'
    Test-Case 'it names the exception' ($mid.why -match 'boom in the middle') 'True'
    Test-Case 'without the dirty-tree advice' ($mid.next -match 'dirty') 'False'
    Test-Case 'and stops for good' $mid.keepMark 'False'
    $dead = Get-RunFailureStop -Target 'A.1' -Message '0xE9' -AgentLaunched $true -NativeWorks $false
    Test-Case 'a runner without native commands says so' ($dead.why -match 'can no longer start native commands') 'True'
    Test-Case 'and keeps its mark for the watchdog to restart it' $dead.keepMark 'True'
    Test-Case 'this process can start one' (Test-NativeCommand) 'True'

    # A whole sequence, detached the way an unattended one runs: on Windows the runner is
    # then the first process of a hidden console of its own, and owns its conhost.exe.
    $phasekit = Join-Path $PSScriptRoot '..' 'bin' 'phasekit.ps1'
    $env:PHASEKIT_NO_LEGACY_NOTE = '1'  # as tools/run-tests.ps1 sets it: the same output run on its own
    function New-StallProject([string] $Name) {
        $repo = Join-Path $root $Name
        New-Item -ItemType Directory -Path $repo -Force | Out-Null
        git -C $repo init -q -b main 2>$null
        git -C $repo config user.email 'test@example.invalid'
        git -C $repo config user.name 'test'
        Set-Content -LiteralPath (Join-Path $repo 'PLAN.md') -Value ("# Plan`n`n## 1. PHASE A - Only`n`n### A.1 - The only task`n`n" +
            "**Problem.** nothing yet`n`n**Done when.** work.txt exists`n`n## 2. Ledger`n`n- [ ] A.1 the only task`n")
        Set-Content -LiteralPath (Join-Path $repo 'PROMPTS.md') -Value "# Prompts`n`n## task`n`nDo {{TASK}}.`n"
        Set-Content -LiteralPath (Join-Path $repo '.gitignore') -Value "logs/`nhome/`n"
        $cfg = [ordered]@{
            plan = 'PLAN.md'; prompts = 'PROMPTS.md'; logDir = 'logs'; model = 'sonnet'; effort = 'medium'
            # 15 s: before it hangs, the first call looks up the runner's console hosts, and the
            # resume does the task with git; both have to fit before the guard steps in.
            notify = $false; lessons = $false; handoff = $false; review = $false; stallMinutes = 0.25
            gates = @(@{ name = 'work'; cwd = '.'; run = 'if (Test-Path work.txt) { $global:LASTEXITCODE = 0 } else { $global:LASTEXITCODE = 1 }' })
            autoSequence = @('A.1')
        }
        $cfg | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath (Join-Path $repo 'phasekit.json')
        git -C $repo add -A 2>$null; git -C $repo commit -q -m 'start' 2>$null
        return $repo
    }
    function Invoke-DetachedSequence([string] $Repo, [string] $Mode) {
        foreach ($f in 'calls.txt', 'hosts.txt') { Remove-Item -LiteralPath (Join-Path $bin $f) -ErrorAction SilentlyContinue }
        $saved = @{ PK_STALL_MODE = $env:PK_STALL_MODE; PK_STALL_REPO = $env:PK_STALL_REPO
                    PHASEKIT_HOME = $env:PHASEKIT_HOME; PHASEKIT_DETACHED = $env:PHASEKIT_DETACHED }
        $env:PK_STALL_MODE = $Mode
        $env:PK_STALL_REPO = $Repo
        $env:PHASEKIT_HOME = Join-Path $Repo 'home'
        $env:PHASEKIT_DETACHED = $null
        # The runner, and the agent after it, start in the temporary repository: a working
        # directory inherited from the suite would be this repository.
        Push-Location -LiteralPath $Repo
        try { $out = (& pwsh -NoProfile -File $phasekit auto -Config (Join-Path $Repo 'phasekit.json') -Detach -NoFollow 2>&1) -join "`n" }
        finally {
            Pop-Location
            foreach ($k in $saved.Keys) { [Environment]::SetEnvironmentVariable($k, $saved[$k]) }
        }
        $runnerPid = if ($out -match 'Detached: pid (\d+)') { [int] $Matches[1] } else { 0 }
        $deadline = (Get-Date).AddSeconds(240)
        while ($runnerPid -and (Get-Process -Id $runnerPid -ErrorAction SilentlyContinue) -and (Get-Date) -lt $deadline) { Start-Sleep -Milliseconds 500 }
        $finished = $runnerPid -and -not (Get-Process -Id $runnerPid -ErrorAction SilentlyContinue)
        if (-not $finished -and $runnerPid) { Stop-ProcessTree -Id $runnerPid }
        $read = { param($p) if (Test-Path -LiteralPath $p) { Get-Content -LiteralPath $p -Raw } else { '' } }
        return [pscustomobject]@{
            out = $out; pid = $runnerPid; finished = $finished
            calls = @(Get-Content -LiteralPath (Join-Path $bin 'calls.txt') -ErrorAction SilentlyContinue).Count
            hosts = @(Get-Content -LiteralPath (Join-Path $bin 'hosts.txt') -ErrorAction SilentlyContinue)
            stop = & $read (Join-Path $Repo 'logs' 'auto-stopped.txt')
            done = Test-Path -LiteralPath (Join-Path $Repo 'logs' 'auto-finished.txt')
            marked = Test-Path -LiteralPath (Get-RunnerFile -Config ([pscustomobject]@{ logDir = (Join-Path $Repo 'logs') }))
            merged = [bool] (git -C $Repo log main --oneline | Select-String 'Merge branch')
        }
    }

    # What this repository looked like before any sequence ran, to show none touched it.
    $here = Join-Path $PSScriptRoot '..'
    $before = "$(git -C $here rev-parse HEAD)|$((git -C $here status --porcelain) -join ';')"

    Write-Host 'a silent agent in a detached sequence'
    $env:PK_STALL_MODE = $null
    $r = Invoke-DetachedSequence -Repo (New-StallProject 'detached') -Mode 'work'
    Test-Case 'the runner was detached' ($r.pid -gt 0) 'True'
    Test-Case 'and ended by itself' $r.finished 'True'
    Test-Case 'the stuck agent was stopped and resumed' $r.calls 2
    Test-Case 'the fake found the runner by its mark' (@($r.hosts | Where-Object { $_ -match '^refused' }).Count) 0
    if ($IsWindows) {
        $owned = @($r.hosts | Where-Object { $_ -match '^host ' })
        Test-Case 'the detached runner owns a console host' ($owned.Count -gt 0) 'True'
        Test-Case 'which survives the guard' (@($r.hosts | Where-Object { $_ -match '^alive \d+ False$' }).Count) 0
        Test-Case 'every one of them' (@($r.hosts | Where-Object { $_ -match '^alive \d+ True$' }).Count) $owned.Count
    }
    Test-Case 'the runner carried on with git and merged the target' $r.merged 'True'
    Test-Case 'the sequence finished' $r.done 'True'
    Test-Case 'with no stop note' $r.stop ''

    if ($IsWindows) {
        Write-Host 'a runner that lost its console mid-run'
        $r = Invoke-DetachedSequence -Repo (New-StallProject 'no-console') -Mode 'killhost'
        Test-Case 'the fake found the runner by its mark' (@($r.hosts | Where-Object { $_ -match '^refused' }).Count) 0
        Test-Case 'the console host was taken away' (@($r.hosts | Where-Object { $_ -match '^killed ' }).Count -gt 0) 'True'
        Test-Case 'the runner ended by itself' $r.finished 'True'
        Test-Case 'the stop note is not "could not start"' ($r.stop -match 'could not start') 'False'
        Test-Case 'it says the runner cannot start native commands' ($r.stop -match 'can no longer start native commands') 'True'
        Test-Case 'and the mark stays for the watchdog' $r.marked 'True'
    }

    Write-Host 'this repository, after both sequences'
    $after = "$(git -C $here rev-parse HEAD)|$((git -C $here status --porcelain) -join ';')"
    Test-Case 'has the same commit and the same working tree' ($after -eq $before) 'True'

    Write-Host 'settings'
    $dir = Join-Path $root 'cfg'
    New-Item -ItemType Directory -Path $dir -Force | Out-Null
    Set-Content -LiteralPath (Join-Path $dir 'phasekit.json') -Value '{ "gates": [] }'
    Test-Case 'on by default, at 45 minutes' (Get-PhaseKitConfig -Path (Join-Path $dir 'phasekit.json')).stallMinutes 45
    Set-Content -LiteralPath (Join-Path $dir 'phasekit.json') -Value '{ "stallMinutes": 0, "gates": [] }'
    Test-Case '0 turns it off' (Get-PhaseKitConfig -Path (Join-Path $dir 'phasekit.json')).stallMinutes 0
    Set-Content -LiteralPath (Join-Path $dir 'phasekit.json') -Value '{ "stallMinutes": "soon", "gates": [] }'
    $threw = $false
    try { $null = Get-PhaseKitConfig -Path (Join-Path $dir 'phasekit.json') } catch { $threw = $_.Exception.Message -match 'stallMinutes' }
    Test-Case 'a value that is not minutes is refused' $threw 'True'
}
finally {
    $env:PATH = $savedPath
    $env:PK_STALL_MODE = $savedMode
    $env:PK_STALL_TALK = $savedTalk
    Remove-Item -LiteralPath $root -Recurse -Force -ErrorAction SilentlyContinue
}

Write-Host ''
if ($fails) { Write-Host "$fails failed." -ForegroundColor Red; exit 1 }
Write-Host 'all green.' -ForegroundColor Green
