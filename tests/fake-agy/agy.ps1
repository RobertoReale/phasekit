<#
    A stand-in for the Antigravity CLI (agy), in the stream-json shape measured against agy
    1.5.9: {"event":"init"|"step_update"|"result", ...} with a conversation_id. It does, in
    the current directory, what each kind of call would:

      run      (no --conversation, no --mode plan)  commits the target's work, ticks the box
      resume   (--conversation <id>)                creates good.txt and commits it
      review   (--mode plan)                        answers PK_REVIEWS' next verdict
      arbiter  (--mode plan, and the prompt says    answers PK_ARBITER: ANSWER (the default),
                "You are the ARBITER" or asks for   ESCALATE or NONE
                a DECISION)
      fresh    (no --conversation, and the prompt   a hand-over (a fix round on another CLI, a
                says "Why you are taking over")     spent allowance): does the task, commits

    PK_AGY_REVIEWS, when set, gives the agy reviewer its own verdicts (else PK_REVIEWS).

    PK_AGY_DENY=<n> refuses the first n review (or arbiter) calls the way agy 1.5.11 refuses
    a command outside the allow rule: a failed run_command step, a stderr line, and a result
    that says SUCCESS with an empty response and a denied_actions entry. A refused call uses
    up no verdict.

    PK_AGY_LIMIT=1 makes every call fail with a quota error, the way a spent plan would.
    Calls go to $env:PK_FAKE_DIR/calls.txt as "agy-<kind> <model> <mode>", prompts to
    prompts.txt, and the --settings JSON to settings.txt.
#>
$a = @($args)
function Get-Arg([string] $Name) { $i = [array]::IndexOf($a, $Name); if ($i -ge 0 -and $i + 1 -lt $a.Count) { return [string] $a[$i + 1] } return '' }

# `agy models` (phasekit doctor), in agy 1.5.11's shape: a "Fetching" line, then
# "<id><tab><label>". PK_AGY_MODELS=a,b replaces the list. Not a call: nothing is recorded.
if ($a.Count -ge 1 -and $a[0] -eq 'models') {
    $ids = if ($env:PK_AGY_MODELS) { @($env:PK_AGY_MODELS -split ',') }
           else { @('gemini-fake', 'gemini-flash-fake', 'claude-opus-fake', 'gemini-4-hydrogen-high', 'gemini-4-hydrogen-xhigh',
                    'gemini-4-argon-high', 'gemini-3.8-flash-medium', 'claude-opus-5-5-high') }
    'Fetching available models...'
    foreach ($id in $ids) { "$id`t$id" }
    exit 0
}
$dir = $env:PK_FAKE_DIR
$prompt = Get-Arg '-p'
# A prompt too long for the command line comes as a short one naming a file ("Prompt file:
# <path>"): read it, as the real agent is told to. The file and the length of what came on
# the command line go to promptfiles.txt.
if ($prompt -match '(?m)^Prompt file: (.+?)\s*$' -and (Test-Path -LiteralPath $Matches[1])) {
    $promptFile = $Matches[1]
    Add-Content -LiteralPath (Join-Path $dir 'promptfiles.txt') -Value ("{0} {1}" -f $prompt.Length, $promptFile)
    $prompt = [System.IO.File]::ReadAllText($promptFile, [System.Text.UTF8Encoding]::new($false))
}
$conv = Get-Arg '--conversation'
$mode = Get-Arg '--mode'
$kind = if ($mode -eq 'plan') { if ($prompt -match 'You are the ARBITER|DECISION: ANSWER') { 'arbiter' } else { 'review' } } elseif ($conv) { 'resume' } elseif ($prompt -match 'Why you are taking over') { 'fresh' } else { 'run' }
Add-Content -LiteralPath (Join-Path $dir 'calls.txt') -Value ("agy-{0} {1} {2}" -f $kind, (Get-Arg '--model'), $mode)
Add-Content -LiteralPath (Join-Path $dir 'prompts.txt') -Value ("=== agy-$kind`n$prompt")
Add-Content -LiteralPath (Join-Path $dir 'settings.txt') -Value (Get-Arg '--settings')
$count = @(Get-Content -LiteralPath (Join-Path $dir 'calls.txt') | Where-Object { $_ -like "agy-$kind *" }).Count

$cid = if ($conv) { $conv } else { [guid]::NewGuid().ToString() }
function Out-Event($o) { $o | ConvertTo-Json -Depth 8 -Compress }

if ($env:PK_AGY_LIMIT -eq '1') {
    Out-Event @{ event = 'result'; result = @{ conversation_id = $cid; status = 'ERROR'; response = ''; error = 'RESOURCE_EXHAUSTED: weekly quota for Gemini models reached' } }
    [Console]::Error.WriteLine('error: RESOURCE_EXHAUSTED: weekly quota for Gemini models reached')
    exit 1
}

Out-Event @{ event = 'init'; conversation_id = $cid; init = @{ model = (Get-Arg '--model'); cwd = (Get-Location).Path } }
Out-Event @{ event = 'step_update'; step_update = @{ conversation_id = $cid; step_index = 0; state = 'DONE'; step_type = 'user_input' } }

$deny = 0
[void] [int]::TryParse([string] $env:PK_AGY_DENY, [ref] $deny)
if ($kind -in @('review', 'arbiter') -and $count -le $deny) {
    $line = 'Select-String -Path PLAN.md -Pattern "A.1" | Select-Object -First 5'
    $why = "permission check failed for unsandboxed `"$line`": user denied permission to run command:`n$line"
    Out-Event @{ event = 'step_update'; step_update = @{ conversation_id = $cid; step_index = 1; state = 'ERROR'; step_type = 'tool'; tool_name = 'run_command'; tool_info = @{ name = 'run_command'; parameters = @{ CommandLine = $line }; error = @{ type = 'TOOL_ERROR'; message = $why } } } }
    [Console]::Error.WriteLine('jetski: no output produced - a tool required the "command" permission that headless mode cannot prompt for, so it was auto-denied.')
    Out-Event @{ event = 'result'; result = @{ conversation_id = $cid; status = 'SUCCESS'; response = ''; num_turns = 1; denied_actions = @(@{ action = 'command'; display_name = 'Bash' }) } }
    exit 0
}
$count -= $deny

$text = ''
switch ($kind) {
    'run' {
        Set-Content -LiteralPath 'work.txt' -Value 'work'
        $plan = Get-Content -LiteralPath 'PLAN.md' -Raw
        Set-Content -LiteralPath 'PLAN.md' -Value ($plan -replace '- \[ \] A\.1', '- [x] A.1') -NoNewline
        git add -A 2>&1 | Out-Null
        git commit -q -m 'feat: A.1' 2>&1 | Out-Null
        Out-Event @{ event = 'step_update'; step_update = @{ conversation_id = $cid; step_index = 1; state = 'DONE'; step_type = 'tool'; tool_name = 'run_command'; tool_info = @{ name = 'run_command'; parameters = @{ CommandLine = 'git commit -m "feat: A.1"' }; output = 'Command exited with code 0.' } } }
        $text = "Done on Antigravity.`n`nLESSONS`nNONE"
    }
    { $_ -in @('resume', 'fresh') } {
        # Taking over may find the task's own work missing (a session cut off by its
        # allowance before it committed): do that part too.
        Set-Content -LiteralPath 'work.txt' -Value 'work'
        $plan = Get-Content -LiteralPath 'PLAN.md' -Raw
        Set-Content -LiteralPath 'PLAN.md' -Value ($plan -replace '- \[ \] A\.1', '- [x] A.1') -NoNewline
        Set-Content -LiteralPath 'good.txt' -Value 'fixed'
        git add -A 2>&1 | Out-Null
        git commit -q -m 'fix: A.1' 2>&1 | Out-Null
        $text = 'Fixed it on Antigravity.'
    }
    'review' {
        $list = if ($env:PK_AGY_REVIEWS) { $env:PK_AGY_REVIEWS } else { $env:PK_REVIEWS }
        $verdicts = @(($list -split ',') | Where-Object { $_ })
        $v = if ($count -le $verdicts.Count) { $verdicts[$count - 1] } else { 'PASS' }
        $text = "Read the diff.`n`nVERDICT: $v`n1. work.txt:1 - wrong - the task says so"
    }
    'arbiter' {
        switch ($env:PK_ARBITER) {
            'ESCALATE' { $text = "Read the plan.`n`nDECISION: ESCALATE`nThis removes a feature users see; the owner must choose. Recommend (b)." }
            'NONE'     { $text = 'I have thoughts but no decision.' }
            default    { $text = "Read the plan and the code.`n`nDECISION: ANSWER`nTake option (a): the plan supports it and nothing visible changes. Finish the task, run the gates, commit." }
        }
    }
}
Out-Event @{ event = 'step_update'; step_update = @{ conversation_id = $cid; step_index = 2; state = 'DONE'; step_type = 'agent_response'; text_delta = $text } }
Out-Event @{ event = 'result'; result = @{ conversation_id = $cid; status = 'SUCCESS'; response = $text; num_turns = 1 } }
exit 0
