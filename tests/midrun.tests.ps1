<#
    A passing error mid-run (PLAN.md 1.16). "Stream was not readable" stopped the runner
    three times while it read the agent's output, and left the agent running with nobody
    reading it. The cause was Add-Content meeting a holder of the log (logshare.tests.ps1
    pins the append itself). Here: the agent is stopped with the error, the whole error is
    in the log and the journal, a sequence resumes the same conversation twice and stops on
    a third error, a refusal to start is still not retried, and a holder of the log no
    longer stops anything. The fake agent is a process of its own, as a real one is, and the
    sequences run detached, as an unattended one does.

        pwsh -NoProfile -File tests/midrun.tests.ps1
#>
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot '..' 'lib' 'PhaseKit.ps1')

$fails = 0
function Test-Case($name, $got, $expected) {
    $ok = "$got" -eq "$expected"
    if (-not $ok) { $script:fails++ }
    $mark = if ($ok) { 'ok  ' } else { 'FAIL' }
    $colour = if ($ok) { 'Green' } else { 'Red' }
    Write-Host ("  {0}  {1,-62} -> {2,-8} (expected {3})" -f $mark, $name, $got, $expected) -ForegroundColor $colour
}

$root = Join-Path ([IO.Path]::GetTempPath()) ('phasekit-midrun-test-' + [guid]::NewGuid().ToString('N'))
$bin = Join-Path $root 'bin'
New-Item -ItemType Directory -Path $bin -Force | Out-Null
$saved = @{}
foreach ($k in 'PATH', 'PK_MIDRUN_MODE', 'PK_MIDRUN_FAULTS', 'PK_MIDRUN_DIR', 'PK_MIDRUN_REPO', 'PK_MIDRUN_LOG',
               'PHASEKIT_TEST_STREAM_FAULT', 'PHASEKIT_HOME', 'PHASEKIT_DETACHED') {
    $saved[$k] = [Environment]::GetEnvironmentVariable($k)
}

# The line the fake prints for the runner's read to throw on (Invoke-Agent, for tests only).
$faultLine = '{"type":"system","subtype":"stream_fault"}'

# A claude that is a process of its own. It records into PK_MIDRUN_DIR: calls.txt, one
# "<n> run|resume <session> <epoch>" per call; pids.txt, "fault <pid>" for a call that
# printed the fault line; outlasted.txt, "<n>" for such a call that nobody stopped.
# PK_MIDRUN_MODE says what it does:
#   fault  the first PK_MIDRUN_FAULTS calls print the fault line after some output and go on
#          working for 90 s; the call after does task A.1 in PK_MIDRUN_REPO
#   hold   the first call holds the newest log in PK_MIDRUN_LOG (a file, or a folder of
#          logs), opened for reading and sharing only writing, while it prints 200 lines
#          - what made Add-Content throw. Then it does task A.1, if there is a repository.
# The repository is a temporary one, checked before anything is written to it.
@'
if ($args -contains 'auth') { exit 0 }
$dir = if ($env:PK_MIDRUN_DIR) { $env:PK_MIDRUN_DIR } else { $PSScriptRoot }
$calls = Join-Path $dir 'calls.txt'
$at = [array]::IndexOf($args, '--resume')
$resumed = if ($at -ge 0) { [string] $args[$at + 1] } else { '' }
$n = 1 + @(Get-Content -LiteralPath $calls -ErrorAction SilentlyContinue).Count
$sid = if ($resumed) { $resumed } else { "s$n" }
Add-Content -LiteralPath $calls -Value ("{0} {1} {2} {3}" -f $n, $(if ($resumed) { 'resume' } else { 'run' }), $sid,
                                        [DateTimeOffset]::UtcNow.ToUnixTimeSeconds())
$repo = $env:PK_MIDRUN_REPO
function Assert-TempRepo {
    $temp = [IO.Path]::GetFullPath([IO.Path]::GetTempPath())
    if (-not $repo -or -not ([IO.Path]::GetFullPath($repo)).StartsWith($temp, [StringComparison]::OrdinalIgnoreCase) -or
        -not (Test-Path -LiteralPath (Join-Path $repo 'phasekit.json'))) { exit 3 }
}
function Invoke-Work {
    Assert-TempRepo
    Set-Content -LiteralPath (Join-Path $repo 'work.txt') -Value 'work'
    $planFile = Join-Path $repo 'PLAN.md'
    $plan = Get-Content -LiteralPath $planFile -Raw
    Set-Content -LiteralPath $planFile -Value ($plan -replace '- \[ \] A\.1', '- [x] A.1') -NoNewline
    git -C $repo add -A 2>&1 | Out-Null
    git -C $repo commit -q -m 'feat: A.1' 2>&1 | Out-Null
}
$say = { param($text) '{"type":"assistant","message":{"content":[{"type":"text","text":"' + $text + '"}]},"session_id":"' + $sid + '"}' }
'{"type":"system","subtype":"init","session_id":"' + $sid + '","cwd":"."}'
1..20 | ForEach-Object { & $say "Reading part $_ of the sources." }
switch ($env:PK_MIDRUN_MODE) {
    'fault' {
        if ($n -le [int] $env:PK_MIDRUN_FAULTS) {
            Add-Content -LiteralPath (Join-Path $dir 'pids.txt') -Value "fault $PID $((Get-Process -Id $PID).StartTime.ToUniversalTime().Ticks)"
            '{"type":"system","subtype":"stream_fault"}'
            1..90 | ForEach-Object { Start-Sleep -Seconds 1; & $say 'Still working.' }
            Add-Content -LiteralPath (Join-Path $dir 'outlasted.txt') -Value "$n"
            exit 1
        }
        Invoke-Work
    }
    'hold' {
        $target = $env:PK_MIDRUN_LOG
        if (Test-Path -LiteralPath $target -PathType Container) {
            $target = (Get-ChildItem -LiteralPath $target -Filter 'phase-*.log' | Sort-Object LastWriteTime -Descending | Select-Object -First 1).FullName
        }
        if ($n -eq 1 -and $target) {
            $holder = [IO.FileStream]::new($target, [IO.FileMode]::Open, [IO.FileAccess]::Read, [IO.FileShare]::Write)
            try {
                1..200 | ForEach-Object { & $say "Held line $_." }
                # Held until the runner has written them all, however far behind it is: read
                # through the hold itself, the only way left to read the log.
                $until = (Get-Date).AddSeconds(60)
                while ((Get-Date) -lt $until) {
                    $holder.Position = 0
                    $buf = [byte[]]::new($holder.Length)
                    $got = $holder.Read($buf, 0, $buf.Length)
                    if ([Text.Encoding]::UTF8.GetString($buf, 0, $got).Contains('Held line 200.')) { break }
                    Start-Sleep -Milliseconds 100
                }
            }
            finally { $holder.Dispose() }
        }
        if ($repo) { Invoke-Work }
    }
}
'{"type":"result","subtype":"success","result":"Done.\n\nLESSONS\nNONE","session_id":"' + $sid + '"}'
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

function Read-Lines([string] $Path) { @(Get-Content -LiteralPath $Path -ErrorAction SilentlyContinue) }
# "<pid> <start ticks>": Windows hands a pid on to another process within seconds on a busy
# machine, so a pid alone, looked up later, can be anybody's. A process counts as the agent
# only while it has the pid and the start the agent wrote down.
function Get-FaultPids([string] $Dir) {
    @(Read-Lines (Join-Path $Dir 'pids.txt') | Where-Object { $_ -match '^fault \d+ \d+$' } | ForEach-Object { ($_ -split ' ', 2)[1] })
}
function Test-Alive([string[]] $Ids) {
    @($Ids | Where-Object {
        $id, $ticks = $_ -split ' '
        $p = Get-Process -Id ([int] $id) -ErrorAction SilentlyContinue
        $start = try { $p.StartTime.ToUniversalTime().Ticks } catch { $null }
        $p -and $start -eq [long] $ticks
    }).Count
}

# A sequence of one task, A.1, in a temporary repository: no review, no lessons, one gate.
$phasekit = Join-Path $PSScriptRoot '..' 'bin' 'phasekit.ps1'
$env:PHASEKIT_NO_LEGACY_NOTE = '1'  # as tools/run-tests.ps1 sets it: the same output run on its own
function New-MidrunProject([string] $Name) {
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
        notify = $false; lessons = $false; handoff = $false; review = $false
        gates = @(@{ name = 'work'; cwd = '.'; run = 'if (Test-Path work.txt) { $global:LASTEXITCODE = 0 } else { $global:LASTEXITCODE = 1 }' })
        autoSequence = @('A.1')
    }
    $cfg | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath (Join-Path $repo 'phasekit.json')
    git -C $repo add -A 2>$null; git -C $repo commit -q -m 'start' 2>$null
    New-Item -ItemType Directory -Path (Join-Path $repo 'rec') -Force | Out-Null
    return $repo
}
# Starts `phasekit auto -Detach` on the repository and returns the detached runner's pid.
# The fake's settings go in the environment the runner is started with, and stay its own.
function Start-DetachedSequence([string] $Repo, [hashtable] $FakeEnv, [switch] $Foreground) {
    $keep = @{}
    $set = @{ PK_MIDRUN_REPO = $Repo; PK_MIDRUN_DIR = (Join-Path $Repo 'rec'); PHASEKIT_HOME = (Join-Path $Repo 'home')
              PHASEKIT_DETACHED = $null; PHASEKIT_TEST_STREAM_FAULT = $faultLine } + $FakeEnv
    foreach ($k in $set.Keys) { $keep[$k] = [Environment]::GetEnvironmentVariable($k); [Environment]::SetEnvironmentVariable($k, $set[$k]) }
    # The runner, and the agent after it, start in the temporary repository: a working
    # directory inherited from the suite would be this repository.
    Push-Location -LiteralPath $Repo
    try {
        # -Foreground: a stop within the 3 s -Detach waits to see its child alive.
        $detach = if ($Foreground) { @() } else { @('-Detach', '-NoFollow') }
        $out = (& pwsh -NoProfile -File $phasekit auto -Config (Join-Path $Repo 'phasekit.json') @detach 2>&1) -join "`n"
    }
    finally {
        Pop-Location
        foreach ($k in $keep.Keys) { [Environment]::SetEnvironmentVariable($k, $keep[$k]) }
    }
    if ($Foreground) { return -1 }
    if ($out -match 'Detached: pid (\d+)') { return [int] $Matches[1] }
    Write-Host $out
    return 0
}
function Wait-DetachedSequence([string] $Repo, [int] $RunnerPid, [int] $Seconds = 420) {
    # -1: a runner in the foreground, which has ended by now.
    $deadline = (Get-Date).AddSeconds($Seconds)
    while ($RunnerPid -gt 0 -and (Get-Process -Id $RunnerPid -ErrorAction SilentlyContinue) -and (Get-Date) -lt $deadline) { Start-Sleep -Milliseconds 500 }
    $finished = $RunnerPid -eq -1 -or ($RunnerPid -gt 0 -and -not (Get-Process -Id $RunnerPid -ErrorAction SilentlyContinue))
    if (-not $finished -and $RunnerPid -gt 0) { Stop-ProcessTree -Id $RunnerPid }
    $read = { param($p) if (Test-Path -LiteralPath $p) { Get-Content -LiteralPath $p -Raw } else { '' } }
    $logs = @(Get-ChildItem -LiteralPath (Join-Path $Repo 'logs') -Filter 'phase-A.1-*.log' -ErrorAction SilentlyContinue | Sort-Object Name)
    return [pscustomobject]@{
        pid = $RunnerPid; finished = $finished
        calls = @(Read-Lines (Join-Path $Repo 'rec' 'calls.txt'))
        faults = @(Get-FaultPids (Join-Path $Repo 'rec'))
        outlasted = @(Read-Lines (Join-Path $Repo 'rec' 'outlasted.txt'))
        journal = @(Read-Lines (Join-Path $Repo 'logs' 'auto-progress.log'))
        stop = & $read (Join-Path $Repo 'logs' 'auto-stopped.txt')
        done = Test-Path -LiteralPath (Join-Path $Repo 'logs' 'auto-finished.txt')
        marked = Test-Path -LiteralPath (Get-RunnerFile -Config ([pscustomobject]@{ logDir = (Join-Path $Repo 'logs') }))
        merged = [bool] (git -C $Repo log main --oneline | Select-String 'Merge branch')
        lastLog = $(if ($logs) { & $read $logs[-1].FullName } else { '' })
    }
}
function Test-Journal($Lines, [string] $Pattern) { [bool] @($Lines | Where-Object { $_ -match $Pattern }).Count }

try {
    # The longest one first, in the background of the others: two resumes wait 30 s and 2 min.
    $here = Join-Path $PSScriptRoot '..'
    $before = "$(git -C $here rev-parse HEAD)|$((git -C $here status --porcelain) -join ';')"
    $threeRepo = New-MidrunProject 'three'
    $threePid = Start-DetachedSequence -Repo $threeRepo -FakeEnv @{ PK_MIDRUN_MODE = 'fault'; PK_MIDRUN_FAULTS = '3' }

    Write-Host 'when to resume'
    Test-Case 'the first error mid-run: in 30 s' (Get-RunErrorWait -Count 1 -AgentLaunched $true) 30
    Test-Case 'the second: in 2 min' (Get-RunErrorWait -Count 2 -AgentLaunched $true) 120
    Test-Case 'the third: no resume, the stop' (Get-RunErrorWait -Count 3 -AgentLaunched $true) 0
    Test-Case 'a refusal to start: none' (Get-RunErrorWait -Count 1 -AgentLaunched $false) 0
    Test-Case 'a runner without native commands: none' (Get-RunErrorWait -Count 1 -AgentLaunched $true -NativeWorks $false) 0
    Test-Case 'no conversation to resume: none' (Get-RunErrorWait -Count 1 -AgentLaunched $true -HasSession $false) 0

    Write-Host 'the whole error'
    function Invoke-Nested { Write-Error -Exception ([System.ArgumentException]::new('Stream was not readable.')) -ErrorAction Stop }
    $record = $null
    try { Invoke-Nested } catch { $record = $_ }
    $lines = @(Format-RunError -ErrorRecord $record)
    Test-Case 'starts with the exception and its type' $lines[0] 'System.ArgumentException: Stream was not readable.'
    Test-Case 'then says where in phasekit it was thrown' ($lines -contains 'where in phasekit:') 'True'
    Test-Case 'naming the function' ([bool] @($lines | Where-Object { $_ -match '^  at Invoke-Nested, .*midrun\.tests\.ps1: line \d+' }).Count) 'True'

    Write-Host 'an error reading the agent''s output'
    $dir = Join-Path $root 'agent'
    New-Item -ItemType Directory -Path $dir -Force | Out-Null
    $env:PK_MIDRUN_DIR = $dir
    $env:PK_MIDRUN_MODE = 'fault'
    $env:PK_MIDRUN_FAULTS = '1'
    $env:PHASEKIT_TEST_STREAM_FAULT = $faultLine
    $log = Join-Path $root 'fault.log'
    $script:StallMinutes = 0
    $threw = $null
    try { $null = Invoke-Agent -ClaudeArgs @('-p', 'go', '--model', 'sonnet') -LogPath $log -SessionFile (Join-Path $root 'session') 6>$null }
    catch { $threw = $_ }
    $env:PHASEKIT_TEST_STREAM_FAULT = $null
    Test-Case 'goes on up as it came' "$($threw.Exception.GetType().Name): $($threw.Exception.Message)" 'ArgumentException: Stream was not readable.'
    $faults = @(Get-FaultPids $dir)
    Test-Case 'the agent had printed the line' $faults.Count 1
    Test-Case 'and is not left running' (Test-Alive $faults) 0
    $text = Get-Content -LiteralPath $log -Raw
    Test-Case 'the log says the run stopped on it' ($text -match '(?m)^\[phasekit\] The run stopped on an error: Stream was not readable\.\r?$') 'True'
    Test-Case 'with the exception' ($text -match '(?m)^\[phasekit\]   System\.ArgumentException: Stream was not readable\.\r?$') 'True'
    Test-Case 'and where in phasekit it was thrown' ($text -match '(?m)^\[phasekit\]     at Invoke-Agent, .*PhaseKit\.ps1: line \d+') 'True'
    Test-Case 'the output before it is logged' ($text -match 'Reading part 20 of the sources') 'True'

    Write-Host 'a holder of the log that shares only writing (the cause)'
    $env:PK_MIDRUN_MODE = 'hold'
    $env:PK_MIDRUN_DIR = Join-Path $root 'hold'
    New-Item -ItemType Directory -Path $env:PK_MIDRUN_DIR -Force | Out-Null
    $log = Join-Path $root 'hold.log'
    $env:PK_MIDRUN_LOG = $log
    $threw = ''
    $code = $null
    try { $code = Invoke-Agent -ClaudeArgs @('-p', 'go', '--model', 'sonnet') -LogPath $log -SessionFile (Join-Path $root 'session') 6>$null }
    catch { $threw = $_.Exception.Message }
    Test-Case 'does not make the read throw' $threw ''
    Test-Case 'the run ends cleanly' $code 0
    Test-Case 'and every line it printed while held is logged' ((Get-Content -LiteralPath $log -Raw) -match 'Held line 200\.') 'True'
    $env:PK_MIDRUN_LOG = $null

    Write-Host 'one error in a detached sequence'
    $repo = New-MidrunProject 'one'
    $r = Wait-DetachedSequence -Repo $repo -RunnerPid (Start-DetachedSequence -Repo $repo -FakeEnv @{ PK_MIDRUN_MODE = 'fault'; PK_MIDRUN_FAULTS = '1' })
    Test-Case 'the runner was detached and ended by itself' ($r.pid -gt 0 -and $r.finished) 'True'
    Test-Case 'two calls: the run, then a resume of its session' (($r.calls | ForEach-Object { ($_ -split ' ')[1..2] -join ' ' }) -join ', ') 'run s1, resume s1'
    $gap = if ($r.calls.Count -ge 2) { [int] ($r.calls[1] -split ' ')[3] - [int] ($r.calls[0] -split ' ')[3] } else { 0 }
    Test-Case 'after the 30 s wait' ($gap -ge 29) 'True'
    Test-Case 'the journal says so' (Test-Journal $r.journal 'A\.1 : stopped mid-run on an error \(1 of 3\): Stream was not readable\. - the agent is stopped; resuming the same conversation in 30 s, at ~\d\d:\d\d:\d\d$') 'True'
    Test-Case 'with the whole error' (Test-Journal $r.journal '^\d\d:\d\d:\d\d      System\.ArgumentException: Stream was not readable\.$') 'True'
    Test-Case 'and where it was thrown' (Test-Journal $r.journal '^\d\d:\d\d:\d\d        at Invoke-Agent, ') 'True'
    Test-Case 'the agent of the failed call is not left running' (Test-Alive $r.faults) 0
    Test-Case 'the target merged' $r.merged 'True'
    Test-Case 'the sequence finished, with no stop note' "$($r.done)|$($r.stop)" 'True|'

    Write-Host 'a refusal to start (1.13)'
    $repo = New-MidrunProject 'dirty'
    Set-Content -LiteralPath (Join-Path $repo 'stray.txt') -Value 'left behind'
    $r = Wait-DetachedSequence -Repo $repo -RunnerPid (Start-DetachedSequence -Repo $repo -FakeEnv @{ PK_MIDRUN_MODE = 'fault'; PK_MIDRUN_FAULTS = '1' } -Foreground)
    Test-Case 'still "could not start"' ($r.stop -match 'A\.1 could not start: ') 'True'
    Test-Case 'with no retry: no agent was called' $r.calls.Count 0
    Test-Case 'and none was waited for' (Test-Journal $r.journal 'resuming the same conversation') 'False'
    Test-Case 'the journal has the error' (Test-Journal $r.journal 'A\.1 : could not start: ') 'True'
    Test-Case 'the stop note is the one 1.13 wrote' ($r.stop -match 'the error, in full') 'False'

    Write-Host 'a holder of the log in a detached sequence'
    $repo = New-MidrunProject 'held'
    $r = Wait-DetachedSequence -Repo $repo -RunnerPid (Start-DetachedSequence -Repo $repo -FakeEnv @{ PK_MIDRUN_MODE = 'hold'; PK_MIDRUN_LOG = (Join-Path $repo 'logs') })
    Test-Case 'the runner ended by itself' $r.finished 'True'
    Test-Case 'one call: nothing threw, nothing was resumed' $r.calls.Count 1
    Test-Case 'the journal has no error' (Test-Journal $r.journal 'stopped mid-run') 'False'
    Test-Case 'the target merged' $r.merged 'True'
    Test-Case 'every line the agent printed while held is logged' (@(Get-ChildItem -LiteralPath (Join-Path $repo 'logs') -Filter 'phase-A.1-*.log' |
        Where-Object { (Get-Content -LiteralPath $_.FullName -Raw) -match 'Held line 200\.' }).Count) 1

    Write-Host 'three errors in a detached sequence'
    $r = Wait-DetachedSequence -Repo $threeRepo -RunnerPid $threePid
    Test-Case 'the runner was detached and ended by itself' ($threePid -gt 0 -and $r.finished) 'True'
    Test-Case 'three calls on one session' (($r.calls | ForEach-Object { ($_ -split ' ')[1..2] -join ' ' }) -join ', ') 'run s1, resume s1, resume s1'
    Test-Case 'the first resumed in 30 s' (Test-Journal $r.journal '\(1 of 3\): Stream was not readable\. - the agent is stopped; resuming the same conversation in 30 s') 'True'
    Test-Case 'the second in 2 min' (Test-Journal $r.journal '\(2 of 3\): Stream was not readable\. - the agent is stopped; resuming the same conversation in 2 min') 'True'
    Test-Case 'the third is not resumed' (Test-Journal $r.journal 'A\.1 : stopped mid-run on an error \(3 of 3\): Stream was not readable\. - not resumed again$') 'True'
    Test-Case 'the honest stop, with the note of 1.13' ($r.stop -match 'A\.1 stopped mid-run on an error: Stream was not readable\.') 'True'
    Test-Case 'which holds the whole error' ($r.stop -match '(?s)--- the error, in full ---.*System\.ArgumentException: Stream was not readable\..*where in phasekit:') 'True'
    Test-Case 'the log holds the stack trace' ($r.lastLog -match '(?m)^\[phasekit\]     at Invoke-Agent, .*PhaseKit\.ps1: line \d+') 'True'
    Test-Case 'no agent is left running' "$($r.faults.Count)|$(Test-Alive $r.faults)" '3|0'
    Test-Case 'none outlived its error' $r.outlasted.Count 0
    Test-Case 'a deliberate stop clears the mark' $r.marked 'False'
    Test-Case 'nothing merged' $r.merged 'False'

    Write-Host 'this repository, after the sequences'
    $after = "$(git -C $here rev-parse HEAD)|$((git -C $here status --porcelain) -join ';')"
    Test-Case 'has the same commit and the same working tree' ($after -eq $before) 'True'
}
finally {
    foreach ($k in $saved.Keys) { [Environment]::SetEnvironmentVariable($k, $saved[$k]) }
    Remove-Item -LiteralPath $root -Recurse -Force -ErrorAction SilentlyContinue
}

Write-Host ''
if ($fails -gt 0) { Write-Host "$fails failing" -ForegroundColor Red; exit 1 }
Write-Host 'all green.' -ForegroundColor Green
exit 0
