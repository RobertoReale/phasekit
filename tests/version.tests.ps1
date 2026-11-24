<#
    Which phasekit ran: `phasekit version`, the version line a fresh log opens with, and the
    logs written before there was one, which every reader must still read the same way.

        pwsh -NoProfile -File tests/version.tests.ps1
#>
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot '..' 'lib' 'PhaseKit.ps1')

$fails = 0
function Test-Case($name, $got, $expected) {
    $ok = "$got" -eq "$expected"
    if (-not $ok) { $script:fails++ }
    $mark = if ($ok) { 'ok  ' } else { 'FAIL' }
    $colour = if ($ok) { 'Green' } else { 'Red' }
    Write-Host ("  {0}  {1,-62} -> {2} (expected {3})" -f $mark, $name, $got, $expected) -ForegroundColor $colour
}

$phasekit = Join-Path $PSScriptRoot '..' 'bin' 'phasekit.ps1'
$shape = '^phasekit (?<v>\d+\.\d+\.\d+) \(pwsh (?<pwsh>\d+\.\d+\.\d+\S*), (?<os>.+)\)$'

$root = Join-Path ([IO.Path]::GetTempPath()) ('phasekit-version-test-' + [guid]::NewGuid().ToString('N'))
$bin = Join-Path $root 'bin'
New-Item -ItemType Directory -Path $bin -Force | Out-Null
$savedPath = $env:PATH

try {
    Write-Host 'the version'
    Test-Case 'the library says 2.0.0' $script:PhaseKitVersion '2.0.0'
    $pyproject = Get-Content -LiteralPath (Join-Path $PSScriptRoot '..' 'pyproject.toml') -Raw
    Test-Case 'so does pyproject.toml' ([regex]::Match($pyproject, '(?m)^version = "([^"]+)"').Groups[1].Value) $script:PhaseKitVersion
    $config = Get-Content -LiteralPath (Join-Path $PSScriptRoot '..' 'src' 'phasekit' 'config.py') -Raw
    Test-Case 'and the Python implementation' ([regex]::Match($config, '(?m)^VERSION = "([^"]+)"').Groups[1].Value) $script:PhaseKitVersion
    $changelog = Get-Content -LiteralPath (Join-Path $PSScriptRoot '..' 'CHANGELOG.md') -Raw
    Test-Case 'and the changelog has an entry for it' ($changelog.Contains("## [$script:PhaseKitVersion]")) 'True'

    Write-Host 'the legacy note'
    # Since 2.0.0 every call says, on stderr, where the Python version is (PLAN.md D4). The
    # suite runner hides it for the other files; this one checks it is there by default.
    # PHASEKIT_DETACHED is cleared as well: the gate may run inside a detached sequence.
    $savedNote = $env:PHASEKIT_NO_LEGACY_NOTE
    $savedDetached = $env:PHASEKIT_DETACHED
    $errFile = Join-Path $root 'stderr.txt'
    New-Item -ItemType Directory -Path $root -Force | Out-Null
    try {
        Remove-Item Env:PHASEKIT_NO_LEGACY_NOTE -ErrorAction SilentlyContinue
        Remove-Item Env:PHASEKIT_DETACHED -ErrorAction SilentlyContinue
        $out = @(& pwsh -NoProfile -File $phasekit version 2>$errFile)
        $err = @(Get-Content -LiteralPath $errFile)
        Test-Case 'by default: exits 0' $LASTEXITCODE 0
        Test-Case 'stdout is still the version line alone' ($out.Count -eq 1 -and [regex]::IsMatch([string] $out[0], $shape)) 'True'
        Test-Case 'stderr is one line' $err.Count 1
        Test-Case 'the note' $err[0] $script:LegacyNote
        Test-Case 'which names the Python install' ($script:LegacyNote.Contains('pipx install phasekit')) 'True'
        Test-Case 'and the page about this version' ($script:LegacyNote.Contains('docs/legacy-pwsh.md')) 'True'
        Test-Case 'and the page is there' (Test-Path -LiteralPath (Join-Path $PSScriptRoot '..' 'docs' 'legacy-pwsh.md')) 'True'

        $out = @(& pwsh -NoProfile -File $phasekit lint 2>$errFile)
        Test-Case 'any other command prints it too' @(Get-Content -LiteralPath $errFile | Where-Object { $_ -eq $script:LegacyNote }).Count 1

        # The profile function in docs/legacy-pwsh.md runs the script with `&`, in the caller's
        # own shell: every call there prints the note, and none leaves anything in its $env.
        $inShell = Join-Path $root 'in-shell.ps1'
        @'
param($phasekit)
foreach ($i in 1..3) { & $phasekit version | Out-Null }
[Console]::Out.WriteLine("left behind: [$env:PHASEKIT_NO_LEGACY_NOTE][$env:PHASEKIT_DETACHED]")
'@ | Set-Content -LiteralPath $inShell
        $out = @(& pwsh -NoProfile -File $inShell $phasekit 2>$errFile)
        Test-Case 'three calls in one shell print it three times' @(Get-Content -LiteralPath $errFile | Where-Object { $_ -eq $script:LegacyNote }).Count 3
        Test-Case 'and leave the shell''s environment as it was' ([string] $out[-1]) 'left behind: [][]'

        $env:PHASEKIT_DETACHED = '1'
        $out = @(& pwsh -NoProfile -File $phasekit version 2>$errFile)
        Test-Case 'a relaunched child (PHASEKIT_DETACHED) does not repeat it' @(Get-Content -LiteralPath $errFile).Count 0
        Remove-Item Env:PHASEKIT_DETACHED

        $env:PHASEKIT_NO_LEGACY_NOTE = '1'
        $out = @(& pwsh -NoProfile -File $phasekit version 2>$errFile)
        Test-Case 'PHASEKIT_NO_LEGACY_NOTE=1 hides it' @(Get-Content -LiteralPath $errFile).Count 0
        Test-Case 'and the version line is the same' ($out.Count -eq 1 -and [regex]::IsMatch([string] $out[0], $shape)) 'True'
    }
    finally {
        if ($null -eq $savedNote) { Remove-Item Env:PHASEKIT_NO_LEGACY_NOTE -ErrorAction SilentlyContinue }
        else { $env:PHASEKIT_NO_LEGACY_NOTE = $savedNote }
        if ($null -eq $savedDetached) { Remove-Item Env:PHASEKIT_DETACHED -ErrorAction SilentlyContinue }
        else { $env:PHASEKIT_DETACHED = $savedDetached }
    }

    Write-Host 'phasekit version'
    $out = @(& pwsh -NoProfile -File $phasekit version)
    Test-Case 'exits 0' $LASTEXITCODE 0
    Test-Case 'prints one line' $out.Count 1
    $m = [regex]::Match([string] $out[0], $shape)
    Test-Case 'shaped "phasekit <v> (pwsh <x>, <os>)"' $m.Success 'True'
    Test-Case 'with the library''s version' $m.Groups['v'].Value $script:PhaseKitVersion
    Test-Case 'the pwsh it runs on' $m.Groups['pwsh'].Value "$($PSVersionTable.PSVersion)"
    Test-Case 'and the OS' $m.Groups['os'].Value ([System.Runtime.InteropServices.RuntimeInformation]::OSDescription.Trim())
    $help = (@(& pwsh -NoProfile -File $phasekit help 6>&1) | ForEach-Object { [string] $_ }) -join "`n"
    Test-Case 'the help lists it' ($help -match '(?m)^\s+phasekit version\s') 'True'

    Write-Host 'a fresh log'
    # A stand-in for claude that only says it started and finished: no quota, no git.
    @'
'{"type":"system","subtype":"init","session_id":"s1","cwd":"."}'
'{"type":"result","subtype":"success","result":"done","session_id":"s1","total_cost_usd":0.5}'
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
    $script:StallMinutes = 0

    $log = Join-Path $root 'phase-X-20261117-120000.log'
    $code = Invoke-Agent -ClaudeArgs @('-p', 'go', '--model', 'sonnet') -LogPath $log -SessionFile (Join-Path $root 'session') 6>$null
    Test-Case 'the agent ran' $code 0
    $lines = @(Get-Content -LiteralPath $log)
    Test-Case 'its first line is the version line' $lines[0] "$script:NoteMarker $(Get-PhaseKitVersionLine)"
    Test-Case 'which has the shape phasekit version prints' ([regex]::IsMatch($lines[0].Substring($script:NoteMarker.Length + 1), $shape)) 'True'
    Test-Case 'and the agent''s output follows it' ($lines[-1] -match '"type":"result"') 'True'

    # A resume after a limit or a stall appends to the same log: one version line, at the top.
    $code = Invoke-Agent -ClaudeArgs @('-p', 'go', '--model', 'sonnet') -LogPath $log -SessionFile (Join-Path $root 'session') 6>$null
    $lines = @(Get-Content -LiteralPath $log)
    # StartsWith, not -like: "[phasekit]" is a wildcard character class to -like.
    Test-Case 'a second attempt on the same log adds no second one' @($lines | Where-Object { $_.StartsWith("$script:NoteMarker phasekit ") }).Count 1
    Test-Case 'and the first line is still it' $lines[0] "$script:NoteMarker $(Get-PhaseKitVersionLine)"
    Test-Case 'after the second attempt''s output' @($lines | Where-Object { $_ -match '"type":"result"' }).Count 2

    Write-Host 'an old log, without the version line'
    # The same agent output, once as a log from before 1.0.0 and once as one written now.
    # Every reader must take the same from both.
    $body = @(
        '[phasekit] account main'
        '{"type":"system","subtype":"init","session_id":"s1","cwd":".","timestamp":"2026-11-17T10:00:00.000Z"}'
        '{"type":"rate_limit_event","rate_limit_info":{"status":"allowed_warning","rateLimitType":"five_hour","resetsAt":1795000000,"utilization":0.8},"timestamp":"2026-11-17T10:00:30.000Z"}'
        '{"type":"assistant","message":{"content":[{"type":"text","text":"Reading the plan."}],"usage":{"input_tokens":10,"cache_read_input_tokens":1000,"cache_creation_input_tokens":200,"output_tokens":50}},"request_id":"req_1","timestamp":"2026-11-17T10:01:00.000Z"}'
        '{"type":"assistant","message":{"content":[{"type":"text","text":"Running the gates."}],"usage":{"input_tokens":5,"cache_read_input_tokens":2000,"cache_creation_input_tokens":100,"output_tokens":80}},"request_id":"req_2","timestamp":"2026-11-17T10:05:00.000Z"}'
        '{"type":"result","subtype":"success","result":"STOP: should the version line also go into the journal?","session_id":"s1","total_cost_usd":1.25,"usage":{"input_tokens":15,"output_tokens":130}}'
    )
    $old = Join-Path $root 'phase-Y-20261001-090000.log'
    $new = Join-Path $root 'phase-Z-20261117-090000.log'
    Set-Content -LiteralPath $old -Value $body
    Set-Content -LiteralPath $new -Value (@("$script:NoteMarker $(Get-PhaseKitVersionLine)") + $body)

    $readUsage = {
        param($p)
        $u = Read-LogUsage -LogPath $p
        "$($u.usd)|$(@($u.requests).Count)|$(@($u.limits).Count)|$($u.active)"
    }
    $uOld = & $readUsage $old
    Test-Case 'the forecast reads its cost and requests' ($uOld -like '1.25|2|1|*') 'True'
    Test-Case 'and the same from a log with the line' (& $readUsage $new) $uOld

    $spend = { param($p) $s = Get-LogSpend -LogPath $p; "$($s.requests)|$($s.peak)|$($s.usd)" }
    Test-Case 'spend reads it' ((& $spend $old) -like '2|*|1.25') 'True'
    Test-Case 'and the same from a log with the line' (& $spend $new) (& $spend $old)

    $words = { param($p) Get-AgentLastWords -LogTail ((Get-Content -LiteralPath $p) -join "`n") }
    Test-Case 'the stop note quotes the agent''s last words' (& $words $old) 'STOP: should the version line also go into the journal?'
    Test-Case 'and the same from a log with the line' (& $words $new) (& $words $old)

    $reason = { param($p) Get-StopReason -LogTail (Get-LastAttemptTail -Lines @(Get-Content -LiteralPath $p)) }
    Test-Case 'why it stopped is read' (& $reason $old) 'stop'
    Test-Case 'and the same from a log with the line' (& $reason $new) (& $reason $old)

    $readings = { param($p) (@(Read-LogReadings -LogPath $p) | ForEach-Object { "$($_.account)/$($_.window)/$($_.pct)" }) -join ',' }
    Test-Case 'the allowance readings are read, with their account' (& $readings $old) 'main/five_hour/0.8'
    Test-Case 'and the same from a log with the line' (& $readings $new) (& $readings $old)

    # A version line alone, as from an agent that died before printing anything: the line
    # is phasekit's own note, never evidence of a limit or a login problem.
    $bare = "$script:NoteMarker $(Get-PhaseKitVersionLine)"
    Test-Case 'a log holding only the line reads as a plain stop' (Get-StopReason -LogTail (Get-LastAttemptTail -Lines @($bare))) 'stop'
}
finally {
    $env:PATH = $savedPath
    Remove-Item -LiteralPath $root -Recurse -Force -ErrorAction SilentlyContinue
}

Write-Host ''
if ($fails -gt 0) { Write-Host "$fails failing" -ForegroundColor Red; exit 1 }
Write-Host 'all green.' -ForegroundColor Green
