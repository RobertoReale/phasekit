<#
    The clock `logs` and `dashboard` read: Get-PhaseKitNow, which PHASEKIT_NOW (an ISO 8601
    instant) freezes so a rendering test reads the same on any day (PLAN.md 2.7). Unset, it
    is the real clock and nothing changes.

        pwsh -NoProfile -File tests/clock.tests.ps1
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

# Write-Host goes to the information stream; 6>&1 brings it back as text to look at.
function Get-Rendered([string] $Line) {
    $script:LastStreamTime = $null
    return ((Write-StreamLine -Line $Line 6>&1) | ForEach-Object { "$_" }) -join "`n"
}

# Whether a reading is the real clock: between two Get-Date taken around it.
function Test-RealClock {
    $before = Get-Date
    $got = Get-PhaseKitNow
    $after = Get-Date
    return ($got -ge $before -and $got -le $after -and $got.Kind -eq 'Local')
}

$phasekit = Join-Path $PSScriptRoot '..' 'bin' 'phasekit.ps1'
$env:PHASEKIT_NO_LEGACY_NOTE = '1'  # as tools/run-tests.ps1 sets it: the same output run on its own
$saved = $env:PHASEKIT_NOW
$root = Join-Path ([IO.Path]::GetTempPath()) ('phasekit-clock-test-' + [guid]::NewGuid().ToString('N'))

# The instant every frozen case names, as this machine's wall clock.
$instant = [datetimeoffset]::new(2026, 6, 10, 8, 30, 0, [timespan]::Zero)
$local = $instant.LocalDateTime

try {
    Write-Host 'unset, the real clock'
    Remove-Item Env:PHASEKIT_NOW -ErrorAction SilentlyContinue
    Test-Case 'unset: what Get-Date says' (Test-RealClock) 'True'
    $first = Get-PhaseKitNow
    Start-Sleep -Milliseconds 30
    Test-Case 'and it moves' ((Get-PhaseKitNow) -gt $first) 'True'
    $env:PHASEKIT_NOW = ''
    Test-Case 'empty: the same' (Test-RealClock) 'True'
    $env:PHASEKIT_NOW = '   '
    Test-Case 'blank: the same' (Test-RealClock) 'True'
    $env:PHASEKIT_NOW = 'next tuesday'
    Test-Case 'unparseable: ignored, the real clock' (Test-RealClock) 'True'

    Write-Host 'set, frozen'
    $env:PHASEKIT_NOW = '2026-06-10T08:30:00Z'
    Test-Case 'a UTC instant, as local time' (Get-PhaseKitNow) $local
    Test-Case 'of kind Local' (Get-PhaseKitNow).Kind 'Local'
    $a = Get-PhaseKitNow
    Start-Sleep -Milliseconds 30
    Test-Case 'and it does not move' ((Get-PhaseKitNow) -eq $a) 'True'
    $env:PHASEKIT_NOW = '2026-06-10T10:30:00+02:00'
    Test-Case 'an instant with an offset: the same instant' (Get-PhaseKitNow) $local
    $env:PHASEKIT_NOW = '2026-06-10T03:30:00-05:00'
    Test-Case 'a negative offset: the same instant' (Get-PhaseKitNow) $local
    $env:PHASEKIT_NOW = '2026-06-10T08:30:00'
    Test-Case 'no offset: read as UTC' (Get-PhaseKitNow) $local
    $env:PHASEKIT_NOW = '2026-06-10T08:30:00.250Z'
    Test-Case 'fractions of a second are kept' (Get-PhaseKitNow).Millisecond 250
    $env:PHASEKIT_NOW = ' 2026-06-10T08:30:00Z '
    Test-Case 'surrounding spaces are ignored' (Get-PhaseKitNow) $local

    Write-Host 'what reads it'
    $env:PHASEKIT_NOW = '2026-06-10T08:30:00Z'
    $hhmmss = $local.ToString('HH:mm:ss')
    $agy = '{"event":"step_update","step_update":{"conversation_id":"c","state":"DONE","step_type":"agent_response","text_delta":"hello"}}'
    Test-Case 'an agy event, which has no time, is dated by it' (Get-Rendered $agy) "$hhmmss  hello"
    $result = '{"type":"result","subtype":"success","is_error":false,"num_turns":3}'
    Test-Case 'so is a claude result before any stamp' ((Get-Rendered $result) -split "`n" | Where-Object { $_ } | Select-Object -First 1) "$hhmmss  DONE  turns=3"
    $stamped = '{"type":"assistant","timestamp":"2026-01-02T03:04:05Z","message":{"content":[{"type":"text","text":"hi"}]}}'
    $own = ([datetime] '2026-01-02T03:04:05Z').ToLocalTime().ToString('HH:mm:ss')
    Test-Case 'an event''s own stamp still wins' (Get-Rendered $stamped) "$own  hi"
    # An account reading taken a minute before the frozen instant: same day, so just the time.
    $t = $instant.ToUnixTimeSeconds() - 60
    $reading = @{ main = @{ five_hour = [pscustomobject]@{ pct = 0.5; resetsAt = $t + 7200; t = $t } } }
    $accounts = { (@(Format-AccountLines -Readings $reading -Accounts @() -Active 'main' -Limits @{}) | ForEach-Object { $_.text }) -join ' ' }
    $readAt = (ConvertFrom-UnixSeconds $t).ToLocalTime()
    Test-Case 'the dashboard''s "today" is the frozen day' ((& $accounts) -match ('read ' + $readAt.ToString('HH:mm') + '$')) 'True'
    $env:PHASEKIT_NOW = '2026-06-11T08:30:00Z'
    $day = $readAt.ToString('ddd HH:mm', [cultureinfo]::InvariantCulture)
    Test-Case 'a day later, the reading carries its weekday' ((& $accounts) -match ('read ' + $day + '$')) 'True'

    Write-Host 'phasekit logs'
    $logs = Join-Path $root '.phasekit' 'logs'
    New-Item -ItemType Directory -Path $logs -Force | Out-Null
    & git init -q $root
    Set-Content -LiteralPath (Join-Path $root 'phasekit.json') -Value '{ "plan": "PLAN.md", "notify": false }'
    $log = Join-Path $logs 'phase-A.1-20260610-082000.log'
    Set-Content -LiteralPath $log -Value '{"event":"init","conversation_id":"c","init":{"cwd":"C:\\work"}}'
    (Get-Item -LiteralPath $log).LastWriteTime = $local.AddMinutes(-10)
    Push-Location $root
    try {
        $env:PHASEKIT_NOW = '2026-06-10T08:30:00Z'
        $frozenOut = (@(& pwsh -NoProfile -File $phasekit logs 6>&1) | ForEach-Object { [string] $_ }) -join "`n"
        Test-Case 'frozen: the age is from the frozen clock' ($frozenOut -match '\(10 min ago\)') 'True'
        Test-Case 'and the agy line carries its time' ($frozenOut -match ([regex]::Escape("$hhmmss  session agy:c"))) 'True'
        (Get-Item -LiteralPath $log).LastWriteTime = (Get-Date).AddMinutes(-3)
        Remove-Item Env:PHASEKIT_NOW
        $realOut = (@(& pwsh -NoProfile -File $phasekit logs 6>&1) | ForEach-Object { [string] $_ }) -join "`n"
        Test-Case 'unset: the age is from the real clock' ($realOut -match '\(3 min ago\)') 'True'
    }
    finally { Pop-Location }
}
finally {
    if ($null -eq $saved) { Remove-Item Env:PHASEKIT_NOW -ErrorAction SilentlyContinue } else { $env:PHASEKIT_NOW = $saved }
    Remove-Item -LiteralPath $root -Recurse -Force -ErrorAction SilentlyContinue
}

Write-Host ''
if ($fails -gt 0) { Write-Host "$fails failing" -ForegroundColor Red; exit 1 }
Write-Host 'all green.' -ForegroundColor Green
