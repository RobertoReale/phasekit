<#
    An agent that loops on compaction is noticed and set back to work (PLAN.md 1.15). The
    pieces first - the ceiling, the context notice and its cut, the hook, the counting - then
    `phasekit auto` against the fake claude: two compactions with no change to the tree resume
    the same conversation with a nudge and a higher ceiling, a third such pair starts a fresh
    conversation handed the notes file, compactions with work between them change nothing, and
    the progress watchdog nudges an agent that works without changing anything; and a stop by
    the guard is handled even once stalls and waits have used up maxRetries.

        pwsh -NoProfile -File tests/loopguard.tests.ps1
#>
. (Join-Path $PSScriptRoot 'models.setup.ps1')

function New-LoopProject([string] $Name, [hashtable] $Settings = @{}, [string] $Notes = '') {
    # A project whose .phasekit/ (the notes) is ignored, as `phasekit init` leaves one.
    $p = New-Project $Name $Settings -Good
    Add-Content -LiteralPath (Join-Path $p.repo '.gitignore') -Value '.phasekit/'
    git -C $p.repo add -A 2>$null; git -C $p.repo commit -q --amend -m 'start' 2>$null
    if ($Notes) {
        $dir = Join-Path $p.repo '.phasekit' 'notes'
        New-Item -ItemType Directory -Path $dir -Force | Out-Null
        Set-Content -LiteralPath (Join-Path $dir 'phase-A.1.md') -Value $Notes
    }
    return $p
}
function Get-Flags($P) {
    $f = Join-Path $P.fake 'flags.txt'
    return @(if (Test-Path $f) { Get-Content -LiteralPath $f | Where-Object { $_ -match '^(run|resume) ' } })
}
function Get-AgentCalls($R) { return (@($R.calls | Where-Object { $_ -match '^(run|resume) ' }) -join ';') }
function Get-LogText($P) { return ((Get-ChildItem -LiteralPath (Join-Path $P.repo 'logs') -Filter 'phase-A.1-*.log' | ForEach-Object { Get-Content -LiteralPath $_.FullName -Raw }) -join "`n") }

try {
    Write-Host 'the pieces'

    $raise = { param($a) $r = Get-RaisedCeilingArgs -ClaudeArgs $a; "$($r.ceiling)|$($r.args -join ' ')" }
    Test-Case '400k is raised to 600k' (& $raise @('--model', 'opus', '--autocompact', '400000')) '600000|--model opus --autocompact 600000'
    Test-Case '600k is raised to 900k, the most' (& $raise @('--autocompact', '600000')) '900000|--autocompact 900000'
    Test-Case '950k is never lowered' (& $raise @('--autocompact', '950000')) '950000|--autocompact 950000'
    Test-Case 'no number, nothing to raise' (& $raise @('--model', 'opus')) '|--model opus'
    $orig = @('--autocompact', '400000'); $null = Get-RaisedCeilingArgs -ClaudeArgs $orig
    Test-Case 'the arguments given are left alone' ($orig -join ' ') '--autocompact 400000'

    Test-Case 'a compact_boundary event is a compaction' (Test-CompactionLine '{"type":"system","subtype":"compact_boundary","compact_metadata":{"trigger":"auto"}}') 'True'
    Test-Case 'the agent writing the word is not' (Test-CompactionLine '{"type":"assistant","message":{"content":[{"type":"text","text":"compact_boundary"}]}}') 'False'

    $cfg = New-Config $plainSection @{}
    Test-Case 'the default ceiling is 400k' $cfg.autoCompact '400000'
    Test-Case 'the watchdog waits 120 min by default' $cfg.noProgressMinutes '120'
    $cfg = New-Config $plainSection @{ noProgressMinutes = 0 }
    Test-Case 'noProgressMinutes 0 turns it off' $cfg.noProgressMinutes '0'
    $err = try { $null = New-Config $plainSection @{ noProgressMinutes = 'soon' }; '' } catch { $_.Exception.Message }
    Test-Case 'a noProgressMinutes that is no number is refused' ($err -match '"noProgressMinutes" is ''soon''') 'True'

    $agy = ConvertTo-AgentCommand -ClaudeArgs @('-p', 'x', '--model', 'agy:gemini-fake', '--settings', '{"hooks":{}}')
    $settings = @(for ($i = 0; $i -lt $agy.args.Count; $i++) { if ($agy.args[$i] -eq '--settings') { $agy.args[$i + 1] } })
    Test-Case 'agy gets its own --settings, not the hook' "$($settings.Count)|$($settings[0] -match 'hooks')" '1|False'

    # The context notice, in a repository of its own.
    $p = New-LoopProject 'notice' @{} -Notes "# notes`nGOAL: port the guard."
    $c = Get-PhaseKitConfig -Path (Join-Path $p.repo 'phasekit.json')
    Set-Content -LiteralPath (Join-Path $p.repo 'piece.txt') -Value 'x'
    $n = Get-ContextNotice -Config $c -Target 'A.1' -Source 'compact'
    Test-Case 'the notice opens with the rule' ($n -match '(?s)^PHASEKIT CONTEXT NOTICE \(task A\.1, after a compaction\)\.\s+RULES FROM NOW ON:\s+1\. Do NOT re-read') 'True'
    Test-Case 'it shows the tree' ($n -match '(?m)^  \?\? piece\.txt\r?$') 'True'
    Test-Case 'and what the branch changed (diff --stat)' ($n -match 'Changes on this branch \(git diff --stat main\):') 'True'
    Test-Case 'and the notes file' ($n -match '(?s)----- \.phasekit/notes/phase-A\.1\.md -----\s+# notes\s+GOAL: port the guard\.') 'True'
    Set-Content -LiteralPath (Join-Path $p.repo '.phasekit' 'notes' 'phase-A.1.md') -Value ('N' * 40000)
    $n = Get-ContextNotice -Config $c -Target 'A.1' -Source 'handover'
    Test-Case 'long notes are cut at 30,000 characters' "$(([regex]::Match($n, 'N{100,}')).Length)|$($n -match 'the notes are cut here, at 30,000 characters')" '30000|True'
    $n = Get-ContextNotice -Config $c -Target 'A.1' -Source 'compact' -MaxChars 9500
    Test-Case 'and the hook''s notice stays under its cap' "$($n.Length -le 9500)|$($n -match 'the notes are cut here')" 'True|True'
    Remove-Item -LiteralPath (Join-Path $p.repo '.phasekit' 'notes' 'phase-A.1.md')
    $n = Get-ContextNotice -Config $c -Target 'A.1' -Source 'resume'
    Test-Case 'no notes file: create it now' ($n -match '\(\.phasekit/notes/phase-A\.1\.md does not exist yet: create it now\.\)') 'True'
    $out = (& pwsh -NoProfile -File $phasekit context-notice A.1 compact -Config (Join-Path $p.repo 'phasekit.json') 2>&1) -join "`n"
    Test-Case 'phasekit context-notice prints it' ($out -match '(?s)^PHASEKIT CONTEXT NOTICE \(task A\.1, after a compaction\).*piece\.txt') 'True'

    $json = Get-ContextHookSettings -Config $c -Target 'A.1' | ConvertFrom-Json
    $hooks = @($json.hooks.SessionStart)
    Test-Case 'the hook runs on compact and on resume' (($hooks | ForEach-Object { $_.matcher }) -join ',') 'compact,resume'
    Test-Case 'each one prints the notice for its source' ($hooks[1].hooks[0].command -match 'context-notice "A\.1" resume -Config "') 'True'
    $hookOut = (& pwsh -NoProfile -Command ('& ' + $hooks[0].hooks[0].command) 2>&1) -join "`n"
    Test-Case 'and the command it runs works' ($hookOut -match '^PHASEKIT CONTEXT NOTICE \(task A\.1, after a compaction\)') 'True'

    # The fingerprint the guard compares: it changes when a file's content does, even where the
    # porcelain status stays the same.
    $p = New-LoopProject 'print'
    $fp = { Get-TreeFingerprint -Dir $p.repo }
    $same = { param([scriptblock] $Change) $before = & $fp; & $Change; "$($before -eq (& $fp))" }
    Test-Case 'a tree left alone keeps its fingerprint' (& $same { }) 'True'
    Set-Content -LiteralPath (Join-Path $p.repo 'draft.txt') -Value 'one'
    Test-Case 'an untracked file written again changes it' (& $same { Add-Content -LiteralPath (Join-Path $p.repo 'draft.txt') -Value 'two' }) 'False'
    New-Item -ItemType Directory -Path (Join-Path $p.repo 'drafts') -Force | Out-Null
    Set-Content -LiteralPath (Join-Path $p.repo 'drafts' 'a.txt') -Value 'a'
    Test-Case 'a new file in an untracked directory changes it' (& $same { Set-Content -LiteralPath (Join-Path $p.repo 'drafts' 'b.txt') -Value 'b' }) 'False'
    Add-Content -LiteralPath (Join-Path $p.repo '.gitignore') -Value '# one'
    Test-Case 'a dirty tracked file edited again changes it' (& $same { Add-Content -LiteralPath (Join-Path $p.repo '.gitignore') -Value '# two' }) 'False'
    git -C $p.repo mv phasekit.json moved.json 2>$null
    $f = & $fp
    Test-Case 'a staged rename: steady, the file looked at, its source not' "$(& $same { })|$($f -match 'R  moved\.json\|\d+@\d+')|$($f -match '(?m)^phasekit\.json')" 'True|True|False'

    # Counting, from the logs: compactions per target, and "looping" while the guard acts.
    $logs = Join-Path $root 'count-logs'
    New-Item -ItemType Directory -Path $logs -Force | Out-Null
    $cb = '{"type":"system","subtype":"compact_boundary","compact_metadata":{"trigger":"auto"}}'
    Set-Content -LiteralPath (Join-Path $logs 'phase-B.1-20261121-100000.log') -Value @($cb, $cb, '{"type":"phasekit","subtype":"loop_guard","state":"looping"}')
    Set-Content -LiteralPath (Join-Path $logs 'phase-B.1-20261121-120000.log') -Value @($cb)
    Set-Content -LiteralPath (Join-Path $logs 'phase-B.2-20261121-130000.log') -Value @($cb, '{"type":"phasekit","subtype":"loop_guard","state":"looping"}')
    Set-Content -LiteralPath (Join-Path $logs 'phase-B.3-20261121-140000.log') -Value @('{"type":"assistant","message":{"content":[{"type":"text","text":"{\"type\":\"system\",\"subtype\":\"compact_boundary\"}"}]}}')
    $s = Get-CompactionSummary -LogDir $logs
    Test-Case 'compactions per target, over all its logs' (($s.Values | ForEach-Object { "$($_.target)=$($_.compactions)/$($_.looping)" }) -join ' ') 'B.1=3/False B.2=1/True'
    Test-Case 'the status note' "$(Format-CompactionNote $s['B.1'])|$(Format-CompactionNote $s['B.2'])" '  (3 compactions)|  (1 compaction, looping)'

    Write-Host 'the loop guard, end to end'

    # Two compactions with no change: the same conversation, a higher ceiling, the nudge.
    $p = New-LoopProject 'pair'
    $r = Invoke-Sequence $p @{ PK_COMPACT = '2' }
    $flags = Get-Flags $p
    Test-Case 'the run goes on and lands' "$($r.code)|$($r.merged)" '0|True'
    Test-Case 'the agent is resumed after the pair' (Get-AgentCalls $r) 'run sonnet medium;resume sonnet medium'
    Test-Case 'with a higher ceiling' (($flags | ForEach-Object { ($_ -split ' ')[1] }) -join ';') 'autocompact=400000;autocompact=600000'
    Test-Case 'and told it is looping' ($r.prompts -match '=== resume\s+PHASEKIT LOOP GUARD: your context was compacted twice in a row with no change to the files') 'True'
    Test-Case 'every call has the hook' (@($flags | Where-Object { $_ -match 'settings=\{"hooks":\{"SessionStart":' -and $_ -match 'context-notice' }).Count) '2'
    Test-Case 'a line in the journal' ($r.journal -match 'A\.1 : Loop guard: A\.1 was compacted twice in a row with no change to the files \(pair 1 of 3\)') 'True'
    $log = Get-LogText $p
    Test-Case 'and in the log, with the guard''s mark' "$($log -match '\[phasekit\] Loop guard: A\.1 was compacted twice')|$($log -match '"subtype":"loop_guard","state":"looping"')" 'True|True'
    Test-Case 'the guard is done once the run is' (Get-CompactionSummary -LogDir (Join-Path $p.repo 'logs'))['A.1'].looping 'False'
    $status = (& pwsh -NoProfile -File $phasekit status -Config (Join-Path $p.repo 'phasekit.json') 2>&1) -join "`n"
    Test-Case 'phasekit status shows the compactions' ($status -match '\[x\] A\.1 the only task  \(2 compactions\)') 'True'

    # Three pairs: two nudges, then a fresh conversation handed the notes.
    $p = New-LoopProject 'three' -Notes "# notes`nNOTES-MARKER: write limits.py first."
    $r = Invoke-Sequence $p @{ PK_COMPACT = '2,2,2' }
    $flags = Get-Flags $p
    Test-Case 'the run lands' "$($r.code)|$($r.merged)" '0|True'
    Test-Case 'resume, resume, then a fresh run' (Get-AgentCalls $r) 'run sonnet medium;resume sonnet medium;resume sonnet medium;run sonnet medium'
    Test-Case 'ceilings 400k, 600k, 900k, then 400k again' (($flags | ForEach-Object { ($_ -split ' ')[1] -replace 'autocompact=', '' }) -join ';') '400000;600000;900000;400000'
    $fresh = ($r.prompts -split '(?m)^=== ')[-1]
    Test-Case 'the fresh conversation is told why and gets the notes' "$($fresh -match 'PHASEKIT LOOP GUARD: the conversation before this one')|$($fresh -match 'NOTES-MARKER: write limits\.py first\.')" 'True|True'
    Test-Case 'the journal says it, counted as a restart' ($r.journal -match 'Picking it up in a fresh conversation \(restart 1 of 2\), handed its notes file') 'True'

    # No fresh conversation left: the run stops and says so. The sequence then does what it does
    # for any run that ends non-zero without a diagnosis, a full context window's included: one
    # resume of the same conversation (here the fake's fourth call, which works).
    $p = New-LoopProject 'no-restarts' @{ usageLimit = @{ maxContextRestarts = 0 } }
    $r = Invoke-Sequence $p @{ PK_COMPACT = '2,2,2' }
    Test-Case 'with maxContextRestarts 0 the third pair starts no fresh conversation' (Get-AgentCalls $r) 'run sonnet medium;resume sonnet medium;resume sonnet medium;resume sonnet medium'
    Test-Case 'the run stops, and the journal says why' "$($r.journal -match 'even after two nudges, and has had 0 fresh conversation\(s\) of 0 already\. Stopping')|$($r.journal -match 'A\.1 : the agent ended with exit 1')" 'True|True'
    Test-Case 'then the sequence''s one resume' ($r.prompts -match '(?s)=== resume\s+PHASEKIT LOOP GUARD.*=== resume\s+PHASEKIT LOOP GUARD.*=== resume\s+Continue where you stopped') 'True'

    # maxRetries used up by stalls and waits: a stop by the guard is handled all the same. The
    # agent is a stub here (Invoke-Agent, in this block's scope only), so the order is exact:
    # a stall, its resume - attempt 1 of 1 - stopped by the guard, then whatever follows.
    $p = New-LoopProject 'retries-spent'
    $spent = {
        param([string[]] $Steps, [int] $Restarts = 2)
        $cfg = Get-PhaseKitConfig -Path (Join-Path $p.repo 'phasekit.json')
        $cfg.maxRetries = 1; $cfg.maxContextRestarts = $Restarts; $cfg.stallMinutes = 0; $cfg.noProgressMinutes = 0.5
        $cfg.notify = $false
        $name = "spent-$($Steps -join '-')-$Restarts"
        $log = Join-Path $root "$name.log"
        $script:AutoJournal = Join-Path $root "$name.journal"
        $script:SessionId = 's1'; $script:ContinuePrompt = 'carry on'
        $script:stubCalls = [System.Collections.Generic.List[string]]::new()
        $script:stubSteps = $Steps
        function Invoke-Agent {
            param([string[]] $ClaudeArgs, [string] $LogPath, [string] $SessionFile)
            $i = $script:stubCalls.Count
            $script:stubCalls.Add(($ClaudeArgs -join ' '))
            $step = if ($i -lt $script:stubSteps.Count) { $script:stubSteps[$i] } else { 'ok' }
            $script:LastAgentStalled = $step -eq 'stall'
            if ($step -eq 'loop') { $script:LoopGuard.pairs = 3; $script:LoopGuard.action = 'loop' }
            if ($step -eq 'idle') { $script:LoopGuard.stretches = 1; $script:LoopGuard.action = 'idle' }
            return [int] ($step -ne 'ok')
        }
        try {
            $code = Invoke-AgentRetries -Config $cfg -Phase 'X' -FirstArgs @('-p', 'go', '--autocompact', '400000') -LogPath $log `
                -SessionFile (Join-Path $root "$name.session") -Common @('--autocompact', '400000') 6>$null
        }
        finally {
            $journal = if (Test-Path $script:AutoJournal) { Get-Content -LiteralPath $script:AutoJournal -Raw } else { '' }
            $script:AutoJournal = $null; $script:LoopGuard = $null
        }
        [pscustomobject]@{ code = $code; calls = @($script:stubCalls); log = (Get-Content -LiteralPath $log -Raw); journal = $journal }
    }
    $r = & $spent @('stall', 'fail')
    Test-Case 'retries spent, no guard: the run ends as before' "$($r.code)|$($r.calls.Count)" '1|2'
    $r = & $spent @('stall', 'idle')
    Test-Case 'retries spent, the watchdog stops it: nudged all the same' "$($r.code)|$($r.calls.Count)|$($r.calls[2] -match '^--resume s1 -p PHASEKIT LOOP GUARD: you worked')" '0|3|True'
    Test-Case 'and the journal and the log say so' "$($r.journal -match 'X : Loop guard: X worked .* \(first stretch of 2\)')|$($r.log -match '\[phasekit\] Loop guard: X worked')" 'True|True'
    $r = & $spent @('stall', 'loop')
    Test-Case 'retries spent, a third pair: a fresh conversation all the same' "$($r.code)|$($r.calls.Count)|$($r.calls[2] -match '^-p carry on\s+PHASEKIT LOOP GUARD: the conversation before this one')" '0|3|True'
    Test-Case 'counted as a restart' ($r.journal -match 'fresh conversation \(restart 1 of 2\)') 'True'
    $r = & $spent @('stall', 'loop') 0
    Test-Case 'retries spent, no fresh conversation left: it stops and says why' "$($r.code)|$($r.calls.Count)|$($r.journal -match 'has had 0 fresh conversation\(s\) of 0 already\. Stopping')" '1|2|True'

    # Work between the compactions: nothing to do. A new file each time, and the three kinds of
    # work the porcelain status does not show after the first write: one untracked file growing,
    # new files in one untracked directory, one dirty tracked file growing.
    foreach ($mode in '1', 'same', 'dir', 'tracked') {
        $p = New-LoopProject "working-$mode"
        $r = Invoke-Sequence $p @{ PK_COMPACT = '3'; PK_COMPACT_WRITE = $mode }
        Test-Case "compactions with changes between them ($mode): one run, no guard" "$($r.code)|$(Get-AgentCalls $r)|$($r.journal -match 'Loop guard')" '0|run sonnet medium|False'
    }

    Write-Host 'the progress watchdog'

    # 12 s with no change: a nudge in the same conversation, then a fresh one. The watchdog counts
    # from the launch, so the fresh conversation's real work must fit in 12 s even on a loaded
    # machine (3 s did not, under the whole suite in parallel), and both busy stretches must not.
    # tests/contract uses the same margins.
    $p = New-LoopProject 'idle' @{ noProgressMinutes = 0.2 }
    $r = Invoke-Sequence $p @{ PK_BUSY = '30,30' }
    Test-Case 'the run lands' "$($r.code)|$($r.merged)" '0|True'
    Test-Case 'nudged once, then a fresh conversation' (Get-AgentCalls $r) 'run sonnet medium;resume sonnet medium;run sonnet medium'
    Test-Case 'the nudge says why' ($r.prompts -match 'PHASEKIT LOOP GUARD: you worked 0\.2 min with no change to the files and no new commit') 'True'
    Test-Case 'the journal says both' "$($r.journal -match 'worked 0\.2 min with no change to the files and no new commit \(first stretch of 2\)')|$($r.journal -match 'fresh conversation \(restart 1 of 2\)')" 'True|True'

    # Busy, and writing one file all the while: work, however long the status stays ` ?? draft.txt`.
    # 20 s of it against a 12 s watchdog.
    $p = New-LoopProject 'busy-writing' @{ noProgressMinutes = 0.2 }
    $r = Invoke-Sequence $p @{ PK_BUSY = '20'; PK_BUSY_WRITE = '1' }
    Test-Case 'an agent that keeps editing one file is left alone' "$($r.code)|$(Get-AgentCalls $r)|$((Get-LogText $p) -match 'Loop guard')" '0|run sonnet medium|False'

    # 0: off.
    $p = New-LoopProject 'idle-off' @{ noProgressMinutes = 0 }
    $r = Invoke-Sequence $p @{ PK_BUSY = '4' }
    Test-Case 'noProgressMinutes 0: no watchdog' ((Get-LogText $p) -match 'Loop guard') 'False'
}
finally {
    $env:PATH = $savedPath
    Remove-Item -LiteralPath $root -Recurse -Force -ErrorAction SilentlyContinue
}

Write-Host ''
if ($fails -gt 0) { Write-Host "$fails failing" -ForegroundColor Red; exit 1 }
Write-Host 'all green.' -ForegroundColor Green
