# PhaseKit — shared functions. Dot-sourced by bin/phasekit.ps1, so everything here
# runs in that script's scope and $script: variables are shared with it.

$ErrorActionPreference = 'Stop'

# Which phasekit this is. CHANGELOG.md has an entry for every value it has taken; the owner
# tags the release, never a run.
$script:PhaseKitVersion = '2.0.0'

# What bin/phasekit.ps1 prints to stderr on every call unless PHASEKIT_NO_LEGACY_NOTE is set:
# since 2.0.0 the Python implementation is the one to install (PLAN.md D4, docs/legacy-pwsh.md).
$script:LegacyNote = 'phasekit: this is the legacy PowerShell version, fixed for real bugs only. ' +
    'Install the Python one: pipx install phasekit (docs/legacy-pwsh.md; PHASEKIT_NO_LEGACY_NOTE=1 hides this note)'

function Get-PhaseKitVersionLine {
    <#
        "phasekit 2.0.0 (pwsh 7.5.4, Microsoft Windows 10.0.26100)": what `phasekit version`
        prints and the first line of every agent log, so a bug report, or a log attached to
        one, says which phasekit it ran on and where.
    #>
    $os = ([string] [System.Runtime.InteropServices.RuntimeInformation]::OSDescription).Trim()
    return "phasekit $script:PhaseKitVersion (pwsh $($PSVersionTable.PSVersion), $os)"
}

function Get-PhaseKitNow {
    <#
        The current instant, as this machine's local time: what `logs` and `dashboard` print
        and compare file times against.

        PHASEKIT_NOW, an ISO 8601 instant (2026-06-10T10:30:00+02:00, or ...Z), freezes it,
        so a rendering test reads the same on whatever day it runs. An instant without an
        offset is read as UTC. Unset, empty or unparseable, this is Get-Date.

        Only "what time is it" reads go through here. Waits, deadlines, timeouts and the
        stall guard keep the real clock: frozen, they would never end.
    #>
    $frozen = $env:PHASEKIT_NOW
    if ($frozen) {
        $at = [datetimeoffset]::MinValue
        if ([datetimeoffset]::TryParse($frozen.Trim(), [cultureinfo]::InvariantCulture,
                [System.Globalization.DateTimeStyles]::AssumeUniversal, [ref] $at)) {
            return $at.LocalDateTime
        }
    }
    return Get-Date
}

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

function Find-PhaseKitConfig {
    <#
        Walks up from a starting directory looking for phasekit.json, so the tool can be
        invoked from anywhere inside the project rather than only from its root.
    #>
    param([string] $From = (Get-Location).Path)

    $dir = (Resolve-Path $From).Path
    while ($dir) {
        $candidate = Join-Path $dir 'phasekit.json'
        if (Test-Path $candidate) { return $candidate }
        $parent = Split-Path -Parent $dir
        if ($parent -eq $dir) { break }
        $dir = $parent
    }
    return $null
}

function Get-PhaseKitConfig {
    param([string] $Path)

    if (-not $Path) { $Path = Find-PhaseKitConfig }
    if (-not $Path) {
        throw "No phasekit.json found here or in any parent directory. Run: phasekit init"
    }

    $raw = Get-Content -LiteralPath $Path -Raw | ConvertFrom-Json
    $configDir = Split-Path -Parent (Resolve-Path $Path).Path

    # Defaults. Everything the user did not set gets a value that works for a
    # single-repo project, which is the common case.
    $cfg = [ordered]@{
        configPath       = $Path
        configDir        = $configDir
        # Where the agent is launched. Must be a directory from which every path the
        # plan mentions is reachable — with a separate notes repo, that is their parent.
        workingDir       = $configDir
        # The git repository that receives the branch and the commits.
        codeDir          = $configDir
        plan             = 'PLAN.md'
        prompts          = 'PROMPTS.md'
        logDir           = '.phasekit/logs'
        model            = 'opus'
        effort           = 'high'
        branchPrefix     = 'plan/phase-'
        # Left empty on purpose: Get-MainBranch detects it from the repository, and a
        # default here would silently win over the detection on a repo whose main is
        # called something else.
        mainBranch       = ''
        requireCleanTree = $true
        maxRetries       = 6
        waitMinutes      = 20
        # How many times one target may be picked up in a fresh conversation after its
        # context window filled. Small on purpose: see Invoke-AgentWithLimitRetry.
        maxContextRestarts = 2
        # Minutes an agent may go without writing a line before it is taken for stuck,
        # stopped and resumed in the same conversation. Long enough for a full gates run
        # inside one tool call; 0 turns the guard off. See Invoke-Agent.
        stallMinutes     = 45
        # Minutes an agent may work - usage-limit waits not counted - with no change to the
        # tree and no new commit. The first such stretch gets a nudge in the same
        # conversation, the next a fresh one. An agent that loops is never silent, so the
        # stall guard cannot see it (measured 2026-11-21: 13 hours, 515 tool calls, no edit).
        # 0 turns the watchdog off. See Invoke-AgentRetries.
        noProgressMinutes = 120
        # Where the conversation is compacted, in tokens. Left to the CLI's own default a
        # long task grows its context monotonically - one measured target reached 542k and
        # spent its last 174 requests above 460k. Nothing in that tail was harder than the
        # work at the start; it was just carrying every earlier turn again, and a request
        # costs what its context costs. Compacting at a ceiling turns that curve into a
        # sawtooth. Set 'auto' to hand the decision back to the CLI.
        # 400k, not the 150k it was: a port reads several thousand lines closely, and after a
        # compaction only the five most recent files come back, a file over 5,000 tokens as a
        # path alone (https://code.claude.com/docs/en/context-window#what-survives-compaction).
        # At 150k one target re-read the same sources and was compacted 30 times in a night.
        # 400k still sits below half of a 1M window, so a request stays cheap - every turn
        # sends the whole conversation (https://code.claude.com/docs/en/costs#why-usage-climbs-in-a-long-session)
        # - and on a 200K model the CLI caps it to the model's window by itself
        # (https://code.claude.com/docs/en/model-config#set-the-auto-compact-window; left alone,
        # the 1M models compact at about 967K:
        # https://code.claude.com/docs/en/model-config#default-auto-compact-thresholds).
        autoCompact      = 400000
        # Off by default, so a project whose agents use an MCP server keeps it. On, the
        # session gets no MCP server at all - not the user's claude.ai connectors either,
        # which an unattended agent writing code has no use for and which put a mail
        # account and a document store within reach of a run nobody is watching.
        strictMcp        = $false
        # When phasekit's own pre-merge gates passed on exactly the tree a new target starts
        # from, the prompt says so, and the agent does not run the whole gate list again
        # before it starts. That run used to cost minutes and tokens to learn what was
        # already measured. Off restores the old behaviour.
        skipVerifiedGates = $true
        # A new target's prompt carries the previous target's final report, so the agent
        # knows what just landed without exploring the code to find out. It is bounded and
        # adds far less context than resuming the previous conversation would.
        handoff          = $true
        # Sound and a desktop notice when the sequence ends or stops to ask. On by
        # default: an unattended run nobody is watching is exactly the one whose stop
        # costs hours before anyone notices.
        notify           = $true
        # How much of the gate list every target pays for. 'full' runs every gate before
        # every merge. 'fast' runs the gates marked "slow" only at the last target of each
        # milestone (see Get-CheckpointInfo): the other targets merge on the quick gates,
        # and a regression a slow gate would have caught surfaces at the milestone's end
        # instead of at the target that caused it. A choice for the person, not a default.
        verify           = 'full'
        # What one agent learned the hard way reaches the next ones: a short, scored list of
        # verified lessons kept outside the task branches, so a failed or discarded target
        # still leaves what it found. See Get-LessonsNote and Update-LessonsFromLog.
        lessons          = $true
        # At most this many lessons are kept, and the prompt carries at most this many
        # characters of them: every line is read by every request of every target.
        lessonsMax       = 30
        lessonsMaxChars  = 6000
        # An independent, read-only reviewer reads each finished target before its merge
        # and tries to show it is wrong. Off by default: it costs a session per target.
        # An autoSequence entry's "review" overrides it for that target. See Invoke-Review.
        review           = $false
        reviewModel      = 'opus'
        reviewEffort     = 'high'
        # What happens when a target's work is rejected - by the gates before its merge, or
        # by the reviewer. Empty: the sequence stops for a person, as it always did. Each
        # entry is one more round in the target's own conversation, told what was wrong:
        # "same" keeps the target's model, "opus/xhigh" (or just "opus") moves up.
        fixRounds        = @()
        # The labels every task section must contain (see Test-PlanLint). Only "Done when"
        # by default: it is what makes a task checkable unattended. A plan written in
        # another language names its own label here.
        planSections     = @('Done when')
        # The label after which a task lists the functions and files it builds on
        # ("Reference: `Get-Foo`, `tools/x.ps1`"). The lint warns about each one the code
        # does not have. Empty: nothing is checked. See Get-PlanReferenceFindings.
        planReferenceLabel = 'Reference'
        # `phasekit auto` checks the plan before it starts, and refuses a plan with errors:
        # a broken plan found at the first target is cheaper than one found at the tenth.
        lintBeforeAuto   = $true
        # And the checks of `phasekit doctor`: every model it may use has its CLI, every
        # Claude account it may use is logged in, every agy model exists. An error refuses
        # the start; a warning is printed and the sequence starts. See Get-DoctorFindings.
        preflight        = $true
        # Antigravity ("agy:<slug>" models): whether a run may fall back on paid AI credits
        # once the plan's quota is spent. Off: it waits for the quota to refresh instead.
        agyCredits       = $false
        # The model each tier of work runs on (see Resolve-TargetModel), and whether
        # phasekit reads a target's tier from its plan section when the entry names none.
        tiers            = $null
        autoTier         = $false
        # Models to hand a target to when its own runs out of usage allowance, in order,
        # instead of waiting for the reset. Empty: wait, as always.
        limitFallback    = @()
        # When a Claude account's allowance runs out, carry on at once under another
        # account on this machine that is not known to be spent (see Select-FreeAccount),
        # before limitFallback and before waiting. Off: switching stays a person's command.
        switchAccounts   = $false
        # When a target stops to ask, an independent read-only model answers the question
        # itself if the answer is technical, and calls a person only for a product choice.
        # Once per target; every answer is written to decisions.md. See Invoke-Arbiter.
        arbiter          = $false
        arbiterModel     = 'opus'
        arbiterEffort    = 'high'
        # Every reviewer; reviewModel is the first. More than one, ideally of different
        # families, and a target passes only if none of them rejects it.
        reviewModels     = @('opus')
        gates            = @()
        # The targets `phasekit auto` walks, in order. See Get-AutoSequence.
        autoSequence     = @()
    }

    foreach ($k in @('workingDir', 'codeDir', 'plan', 'prompts', 'logDir', 'model', 'effort', 'branchPrefix', 'mainBranch')) {
        if ($raw.PSObject.Properties.Name -contains $k -and $raw.$k) { $cfg[$k] = $raw.$k }
    }
    if ($raw.PSObject.Properties.Name -contains 'requireCleanTree') {
        $cfg.requireCleanTree = [bool] $raw.requireCleanTree
    }
    if ($raw.PSObject.Properties.Name -contains 'notify') {
        $cfg.notify = [bool] $raw.notify
    }
    if ($raw.PSObject.Properties.Name -contains 'strictMcp') {
        $cfg.strictMcp = [bool] $raw.strictMcp
    }
    if ($raw.PSObject.Properties.Name -contains 'verify' -and $raw.verify) {
        $v = ([string] $raw.verify).Trim().ToLowerInvariant()
        # A typo here must not quietly mean either mode: 'fats' read as 'full' hides the
        # speed the person asked for, and read as 'fast' skips checks nobody agreed to skip.
        if ($v -notin @('full', 'fast')) {
            throw "phasekit.json: `"verify`" is '$($raw.verify)'. It must be `"full`" or `"fast`"."
        }
        $cfg.verify = $v
    }
    if ($raw.PSObject.Properties.Name -contains 'stallMinutes' -and $null -ne $raw.stallMinutes) {
        $n = 0.0
        if (-not [double]::TryParse("$($raw.stallMinutes)", [Globalization.NumberStyles]::Float,
                [cultureinfo]::InvariantCulture, [ref] $n) -or $n -lt 0) {
            throw "phasekit.json: `"stallMinutes`" is '$($raw.stallMinutes)'. It must be a number of minutes, 0 to turn the guard off."
        }
        $cfg.stallMinutes = $n
    }
    if ($raw.PSObject.Properties.Name -contains 'noProgressMinutes' -and $null -ne $raw.noProgressMinutes) {
        $n = 0.0
        if (-not [double]::TryParse("$($raw.noProgressMinutes)", [Globalization.NumberStyles]::Float,
                [cultureinfo]::InvariantCulture, [ref] $n) -or $n -lt 0) {
            throw "phasekit.json: `"noProgressMinutes`" is '$($raw.noProgressMinutes)'. It must be a number of minutes, 0 to turn the watchdog off."
        }
        $cfg.noProgressMinutes = $n
    }
    foreach ($k in @('lessonsMax', 'lessonsMaxChars')) {
        if ($raw.PSObject.Properties.Name -contains $k -and $null -ne $raw.$k) {
            $n = 0
            if (-not [int]::TryParse("$($raw.$k)", [ref] $n) -or $n -lt 1) {
                throw "phasekit.json: `"$k`" is '$($raw.$k)'. It must be a whole number above 0."
            }
            $cfg[$k] = $n
        }
    }
    $specPattern = '^(agy:)?[\w.-]+(/[\w-]+)?$'
    if ($raw.PSObject.Properties.Name -contains 'reviewModel' -and $raw.reviewModel) {
        # One reviewer or several: "reviewModel": "opus" or ["opus", "agy:gemini-4-hydrogen-high"].
        $list = @($raw.reviewModel | ForEach-Object { ([string] $_).Trim() } | Where-Object { $_ })
        foreach ($m in $list) {
            if ($m -notmatch $specPattern) { throw "phasekit.json: `"reviewModel`" has '$m', which is not a model name." }
        }
        $cfg.reviewModels = $list
        $cfg.reviewModel = $list[0]
    }
    else { $cfg.reviewModels = @($cfg.reviewModel) }
    if ($raw.PSObject.Properties.Name -contains 'reviewEffort' -and $raw.reviewEffort) { $cfg.reviewEffort = [string] $raw.reviewEffort }
    if ($raw.PSObject.Properties.Name -contains 'arbiterModel' -and $raw.arbiterModel) {
        $m = ([string] $raw.arbiterModel).Trim()
        if ($m -notmatch $specPattern) { throw "phasekit.json: `"arbiterModel`" is '$m', which is not a model name." }
        $cfg.arbiterModel = $m
    }
    if ($raw.PSObject.Properties.Name -contains 'arbiterEffort' -and $raw.arbiterEffort) { $cfg.arbiterEffort = [string] $raw.arbiterEffort }
    if ($raw.PSObject.Properties.Name -contains 'tiers' -and $raw.tiers) {
        $tiers = [ordered]@{}
        foreach ($p in $raw.tiers.PSObject.Properties) {
            if ($p.Name -notin @('mechanical', 'standard', 'hard')) {
                throw "phasekit.json: `"tiers`" has '$($p.Name)'. The tiers are mechanical, standard and hard."
            }
            if (([string] $p.Value) -notmatch $specPattern) {
                throw "phasekit.json: tier '$($p.Name)' is '$($p.Value)'. Write a model (`"sonnet`"), a model and effort (`"opus/xhigh`") or `"agy:<id>`"."
            }
            $tiers[$p.Name] = [string] $p.Value
        }
        $cfg.tiers = $tiers
    }
    if ($raw.PSObject.Properties.Name -contains 'limitFallback' -and $null -ne $raw.limitFallback) {
        $fb = @($raw.limitFallback | ForEach-Object { ([string] $_).Trim() } | Where-Object { $_ })
        foreach ($m in $fb) {
            if ($m -notmatch $specPattern) { throw "phasekit.json: `"limitFallback`" has '$m', which is not a model name." }
        }
        $cfg.limitFallback = $fb
    }
    if ($raw.PSObject.Properties.Name -contains 'fixRounds' -and $null -ne $raw.fixRounds) {
        $rounds = @($raw.fixRounds | ForEach-Object { ([string] $_).Trim() })
        foreach ($r in $rounds) {
            # A typo must not become a model name that fails hours later, at the one moment
            # the round was needed.
            if ($r -ne 'same' -and $r -notmatch '^(agy:)?[\w.-]+(/[\w-]+)?$') {
                throw ("phasekit.json: `"fixRounds`" has '$r'. Each entry is `"same`", a model (`"opus`"), a model and " +
                       "effort (`"opus/xhigh`") or an Antigravity model (`"agy:gemini-4-hydrogen-high`").")
            }
        }
        $cfg.fixRounds = $rounds
    }
    if ($raw.PSObject.Properties.Name -contains 'planSections' -and $null -ne $raw.planSections) {
        $cfg.planSections = @($raw.planSections | ForEach-Object { ([string] $_).Trim() } | Where-Object { $_ })
    }
    if ($raw.PSObject.Properties.Name -contains 'planReferenceLabel') {
        # Written with or without its colon; "" or null turns the check off.
        $cfg.planReferenceLabel = ([string] $raw.planReferenceLabel).Trim().TrimEnd(':').Trim()
    }
    foreach ($k in @('skipVerifiedGates', 'handoff', 'lessons', 'review', 'lintBeforeAuto', 'preflight', 'agyCredits', 'autoTier', 'switchAccounts', 'arbiter')) {
        if ($raw.PSObject.Properties.Name -contains $k) { $cfg[$k] = [bool] $raw.$k }
    }
    if ($raw.usageLimit) {
        if ($raw.usageLimit.maxRetries) { $cfg.maxRetries = [int] $raw.usageLimit.maxRetries }
        if ($raw.usageLimit.waitMinutes) { $cfg.waitMinutes = [int] $raw.usageLimit.waitMinutes }
        if ($null -ne $raw.usageLimit.maxContextRestarts) {
            $cfg.maxContextRestarts = [int] $raw.usageLimit.maxContextRestarts
        }
    }
    if ($raw.PSObject.Properties.Name -contains 'autoCompact' -and $raw.autoCompact) {
        $cfg.autoCompact = $raw.autoCompact
    }
    if ($raw.gates) { $cfg.gates = @($raw.gates) }
    if ($raw.autoSequence) { $cfg.autoSequence = @($raw.autoSequence) }

    # Relative paths in the config are relative to the config file, never to the shell's
    # current directory — otherwise the same command means different things depending on
    # where it was typed.
    foreach ($k in @('workingDir', 'codeDir', 'logDir', 'plan', 'prompts')) {
        if (-not [System.IO.Path]::IsPathRooted($cfg[$k])) {
            $cfg[$k] = Join-Path $configDir $cfg[$k]
        }
        # Collapse the "." and ".." segments a relative config produces, so the paths
        # printed at the top of every run are readable rather than a trail of breadcrumbs.
        $cfg[$k] = [System.IO.Path]::GetFullPath($cfg[$k])
    }

    return [pscustomobject] $cfg
}

# ---------------------------------------------------------------------------
# Prompts
# ---------------------------------------------------------------------------

function Read-PhasePrompt {
    <#
        Pulls the fenced block that follows "## Phase N" out of PROMPTS.md and returns it
        verbatim. Passing the text itself rather than "go read section N of that file"
        removes a step where the agent can pick the wrong block — a failure that looks
        like a successful run right up until you read the diff.
    #>
    param(
        [Parameter(Mandatory)] [string] $PromptsFile,
        [Parameter(Mandatory)] [string] $Phase
    )

    if (-not (Test-Path $PromptsFile)) { throw "Prompts file not found: $PromptsFile" }
    $lines = Get-Content -LiteralPath $PromptsFile

    $escaped = [regex]::Escape($Phase)
    $headingPattern = "^##\s+(Phase\s+)?$escaped" + '(?=$|\s|[:\u2014\u2013-])'

    $start = -1
    for ($i = 0; $i -lt $lines.Count; $i++) {
        if ($lines[$i] -match $headingPattern) { $start = $i; break }
    }
    if ($start -lt 0) { return $null }

    # First fenced block after the heading, stopping at the next heading of the same
    # level so a phase with no block does not silently borrow the next phase's.
    $inFence = $false
    $body = New-Object System.Collections.Generic.List[string]
    for ($i = $start + 1; $i -lt $lines.Count; $i++) {
        $line = $lines[$i]
        if (-not $inFence -and $line -match '^##\s') { break }
        if ($line -match '^\s*```') {
            if ($inFence) { break }
            $inFence = $true
            continue
        }
        if ($inFence) { $body.Add($line) }
    }
    if ($body.Count -eq 0) { return $null }
    return ($body -join "`n").Trim()
}

function Get-PlanSectionText {
    <#
        One target's own section of the plan, headline included, as the prompt can quote
        it verbatim.

        This exists because of what a prompt saying "read PLAN.md" actually costs. The
        plan for a real cycle is 126 KB; reading it spends about 16k tokens, and unlike a
        one-off cost it then sits in the context of every request the session goes on to
        make. Over a long target that is several million tokens re-read to hold a document
        the agent needed four hundred words of. The section is quoted instead, and the
        file stays there for the rare task that genuinely needs its neighbours.
    #>
    param(
        [Parameter(Mandatory)] $Config,
        [Parameter(Mandatory)] [string] $Phase
    )

    if (-not (Test-Path $Config.plan)) { return '' }
    $outline = Get-PlanOutline -PlanLines (Get-Content -LiteralPath $Config.plan)
    if (-not $outline.targets.ContainsKey($Phase)) { return '' }

    $t = $outline.targets[$Phase]
    $head = if ($t.title) { "### $Phase - $($t.title)" } else { "### $Phase" }
    return (@($head) + @($t.body)) -join "`n"
}

function Get-TextFingerprint {
    param([string] $Text)
    $sha = [System.Security.Cryptography.SHA256]::Create()
    try { $bytes = $sha.ComputeHash([System.Text.Encoding]::UTF8.GetBytes("$Text")) } finally { $sha.Dispose() }
    return (-join ($bytes[0..7] | ForEach-Object { $_.ToString('x2') }))
}

function Get-GatesFingerprint {
    # Which gates "green" was measured against. A changed gate list makes an old
    # measurement say nothing about the new one.
    param([Parameter(Mandatory)] $Config)
    return Get-TextFingerprint (@($Config.gates) | ConvertTo-Json -Depth 6 -Compress)
}

function Get-GateFingerprint {
    # One gate, as it is written: a gate whose command changed is a different gate, even
    # under the same name.
    param([Parameter(Mandatory)] $Gate)
    return Get-TextFingerprint ($Gate | ConvertTo-Json -Depth 6 -Compress)
}

function Test-SlowGate {
    param($Gate)
    return [bool] ($Gate -and $Gate.PSObject.Properties['slow'] -and $Gate.slow)
}

function Get-Milestone {
    <#
        The group a target belongs to: its id without the last dot-separated part, so
        M4.3 is in M4 and 2.1.4 in 2.1. A target with no dot is its own milestone, which
        makes it a checkpoint: the safe reading of an id this cannot split.
    #>
    param([Parameter(Mandatory)] [string] $Target)
    if ($Target -match '^(.+)\.[^.]+$') { return $Matches[1] }
    return $Target
}

function Get-CheckpointInfo {
    <#
        Whether this target is a checkpoint, the point where every gate runs, slow ones
        included, and which target is the next checkpoint when it is not.

        In 'full' mode every target is one. In 'fast' mode a target is one when it is the
        last of the sequence, when the next target belongs to another milestone, or when
        its autoSequence entry says "checkpoint": true. A target the sequence does not know
        (a manual `phasekit merge` of something unlisted) is one too: when this cannot tell,
        it checks everything.
    #>
    param([Parameter(Mandatory)] $Config, [Parameter(Mandatory)] [string] $Phase)
    $yes = [pscustomobject]@{ checkpoint = $true; next = $Phase }
    if ($Config.verify -ne 'fast') { return $yes }
    $sequence = @()
    try { $sequence = @(Get-AutoSequence -Config $Config) } catch { return $yes }
    $index = -1
    for ($i = 0; $i -lt $sequence.Count; $i++) { if ($sequence[$i].target -eq $Phase) { $index = $i; break } }
    if ($index -lt 0) { return $yes }
    for ($i = $index; $i -lt $sequence.Count; $i++) {
        $here = $sequence[$i]
        $last = ($i -eq $sequence.Count - 1)
        $closes = $last -or $here.checkpoint -or
                  ((Get-Milestone $here.target) -ne (Get-Milestone $sequence[$i + 1].target))
        if ($closes) {
            return [pscustomobject]@{ checkpoint = ($i -eq $index); next = $here.target }
        }
    }
    return $yes
}

function Get-GatePlan {
    <#
        The gates this target merges on, and the ones it leaves to the next checkpoint.
        Outside 'fast' mode, or at a checkpoint, nothing is deferred.
    #>
    param([Parameter(Mandatory)] $Config, [Parameter(Mandatory)] [string] $Phase)
    $all = @($Config.gates | Where-Object { $_ })
    $info = Get-CheckpointInfo -Config $Config -Phase $Phase
    if ($info.checkpoint) {
        return [pscustomobject]@{ run = $all; deferred = @(); checkpoint = $true; next = $info.next }
    }
    return [pscustomobject]@{
        run        = @($all | Where-Object { -not (Test-SlowGate $_) })
        deferred   = @($all | Where-Object { Test-SlowGate $_ })
        checkpoint = $false
        next       = $info.next
    }
}

function Get-GreenGatesFile {
    param([Parameter(Mandatory)] $Config)
    return Join-Path $Config.logDir 'gates-green.json'
}

function Save-GreenGates {
    <#
        Records which gates passed on the tree checked out now: all of them unless -Gates
        names fewer. Written by the merge right after its gates pass, so the next target,
        which starts from that very tree, can be told so instead of measuring it again.
    #>
    param([Parameter(Mandatory)] $Config, [object[]] $Gates)
    if ($null -eq $Gates) { $Gates = @($Config.gates) }
    $tree = ([string] (git -C $Config.codeDir rev-parse 'HEAD^{tree}' 2>$null)).Trim()
    if (-not $tree) { return }
    $dirty = @(git -C $Config.codeDir status --porcelain 2>$null | Where-Object { $_ })
    if ($dirty.Count -gt 0) { return }
    New-Item -ItemType Directory -Path $Config.logDir -Force | Out-Null
    [ordered]@{
        tree  = $tree
        gates = (Get-GatesFingerprint -Config $Config)
        # Each gate that passed, by its own fingerprint, so a target that needs fewer gates
        # than were measured (a fast-mode target after a checkpoint) can still be told.
        each  = @($Gates | Where-Object { $_ } | ForEach-Object { Get-GateFingerprint -Gate $_ })
        at    = (Get-Date).ToString('o')
    } | ConvertTo-Json | Set-Content -LiteralPath (Get-GreenGatesFile -Config $Config) -Encoding utf8
}

function Get-GreenGatesNote {
    <#
        The prompt paragraph that spares an agent the gate run before it starts: only when
        the gates passed on exactly this tree, with exactly this gate list, and nothing in
        the working tree has changed since. Anything else returns '' and the agent measures
        for itself, as before.
    #>
    param([Parameter(Mandatory)] $Config, [string] $Phase)
    if (-not $Config.skipVerifiedGates) { return '' }
    $file = Get-GreenGatesFile -Config $Config
    if (-not (Test-Path -LiteralPath $file)) { return '' }
    try { $green = Get-Content -LiteralPath $file -Raw | ConvertFrom-Json } catch { return '' }
    $tree = ([string] (git -C $Config.codeDir rev-parse 'HEAD^{tree}' 2>$null)).Trim()
    if (-not $tree -or $green.tree -ne $tree) { return '' }
    # What this target needs measured: every gate, or in fast mode away from a
    # checkpoint only the quick ones. It is covered when each of them passed on this tree.
    $plan = if ($Phase) { Get-GatePlan -Config $Config -Phase $Phase } else { $null }
    $needed = if ($plan) { @($plan.run) } else { @($Config.gates | Where-Object { $_ }) }
    $partial = ($plan -and @($plan.deferred).Count -gt 0)
    if ($green.PSObject.Properties['each'] -and $green.each) {
        $passed = @($green.each)
        foreach ($g in $needed) { if ((Get-GateFingerprint -Gate $g) -notin $passed) { return '' } }
    }
    elseif ($green.gates -ne (Get-GatesFingerprint -Config $Config)) { return '' }
    $dirty = @(git -C $Config.codeDir status --porcelain 2>$null | Where-Object { $_ })
    if ($dirty.Count -gt 0) { return '' }
    $when = try { ([datetime] $green.at).ToString('yyyy-MM-dd HH:mm') } catch { "$($green.at)" }
    $short = $tree.Substring(0, [Math]::Min(10, $tree.Length))
    $which = if ($partial) { 'every gate this target needs (' + ((@($needed | ForEach-Object { $_.name })) -join ', ') + ')' }
             else { 'every gate in phasekit.json' }
    return ("ALREADY VERIFIED: phasekit ran $which at $when on exactly the tree " +
            "you start from (tree $short), as the last step before merging the previous target, and " +
            "all of them passed. Nothing has changed since. Wherever the instructions below tell you " +
            "to run the gates BEFORE you start work (a CHECK FIRST item, for example), report that " +
            "item as passed by this note and do not run them. Every instruction to run the gates " +
            "before you COMMIT still applies in full.`n`n")
}

function Get-FastModeNote {
    <#
        In fast mode, away from a checkpoint, the agent is told which gates it leaves to the
        milestone's last target. Without this it follows its rules and runs every gate
        before it commits, and the merge's saving buys nothing. At a checkpoint it is told
        the opposite: the slow gates have not run since the last checkpoint, so a failure in
        one may come from an earlier target and is still this target's to fix.
    #>
    param([Parameter(Mandatory)] $Config, [Parameter(Mandatory)] [string] $Phase)
    if ($Config.verify -ne 'fast') { return '' }
    $slow = @($Config.gates | Where-Object { Test-SlowGate $_ })
    if ($slow.Count -eq 0) { return '' }
    $plan = Get-GatePlan -Config $Config -Phase $Phase
    $names = (@($slow | ForEach-Object { "`"$($_.name)`"" })) -join ', '
    if ($plan.checkpoint) {
        return ("CHECKPOINT: this run is in fast verify mode and $Phase closes its milestone, so " +
                "every gate runs before this merge, including the slow ones ($names). The slow gates " +
                "were skipped by the targets since the last checkpoint. If one fails, the cause may " +
                "be in an earlier target's code; it is still yours to find and fix in this target, " +
                "following your rules on gates.`n`n")
    }
    return ("FAST VERIFY MODE: phasekit will not run these slow gates before merging ${Phase}: " +
            "$names. They run at $($plan.next), the last target of this milestone. Wherever the " +
            "instructions below tell you to run the gates (before you start or before you commit), " +
            "run every other gate and leave these out; name the rest explicitly if your gate runner " +
            "takes names. In your report, list them as deferred to $($plan.next), not as passed. You " +
            "may still run a single slow test file you wrote or changed, when that is the quickest " +
            "way to know it works. Every other instruction about gates applies in full.`n`n")
}

# ---------------------------------------------------------------------------
# Lessons
# ---------------------------------------------------------------------------
#
# Every target is a fresh conversation, so whatever an agent learned the hard way - a
# flaky test and its exact signature, a tool that behaves unexpectedly, a command that
# outlasts the shell - died with it, and the next agent paid for it again. One measured
# project rediscovered the same flaky browser test in four separate targets.
#
# The design follows what the literature found to work and to fail:
#   - The list is edited one item at a time and never rewritten whole. A model asked to
#     rewrite a growing context summarises it into something shorter and vaguer
#     ("context collapse", Agentic Context Engineering, arXiv 2510.04618).
#   - Each lesson carries a score that later agents raise or lower, and a lesson whose
#     score reaches zero is retired (ExpeL, arXiv 2308.10144). That is how the list
#     cleans itself without anyone curating it.
#   - A lesson must name its evidence and keep its condition. Agents write confident,
#     wrong conclusions and then act on them ("memory confabulation", arXiv 2605.29463),
#     and a merged lesson that lost its "when" becomes a wrong rule.
#   - A lesson is a hint. The gates are the judge, and the prompt says so.
#
# The store lives in the log directory, outside every task branch, so a target that fails
# or is thrown away still leaves what it found. phasekit, not the agent, writes it: the
# agent ends its final message with a LESSONS block, and phasekit applies it.

$script:LessonOps = @('ADD', 'CONFIRM', 'WRONG', 'EDIT')
$script:LessonLimits = @{ when = 200; lesson = 400; evidence = 300 }

function Get-LessonsFile {
    param([Parameter(Mandatory)] $Config)
    return Join-Path $Config.logDir 'lessons.json'
}

function New-LessonStore {
    return [ordered]@{ version = 1; nextId = 1; lessons = @(); retired = @(); applied = @() }
}

function Read-LessonStore {
    <#
        The store, or a fresh one when there is none yet. A file that cannot be read is
        reported (ok = $false) and must never be overwritten: losing every lesson to a
        half-written file is worse than not learning one more.
    #>
    param([Parameter(Mandatory)] $Config)
    $file = Get-LessonsFile -Config $Config
    if (-not (Test-Path -LiteralPath $file)) { return [pscustomobject]@{ ok = $true; store = (New-LessonStore); why = '' } }
    try {
        $raw = Get-Content -LiteralPath $file -Raw
        if (-not $raw -or -not $raw.Trim()) { return [pscustomobject]@{ ok = $true; store = (New-LessonStore); why = '' } }
        $d = $raw | ConvertFrom-Json -AsHashtable
        if ($d -isnot [System.Collections.IDictionary] -or -not $d.Contains('lessons')) { throw 'not a lessons file' }
        $store = New-LessonStore
        foreach ($k in @('version', 'nextId')) { if ($d.Contains($k)) { $store[$k] = [int] $d[$k] } }
        foreach ($k in @('lessons', 'retired', 'applied')) { if ($d.Contains($k) -and $d[$k]) { $store[$k] = @($d[$k]) } }
        return [pscustomobject]@{ ok = $true; store = $store; why = '' }
    }
    catch {
        return [pscustomobject]@{ ok = $false; store = $null; why = "$file could not be read ($($_.Exception.Message)); it was left untouched" }
    }
}

function Save-LessonStore {
    <#
        Written to a temporary file and moved into place, so a reader never sees half a
        file and a crash mid-write leaves the previous version.
    #>
    param([Parameter(Mandatory)] $Config, [Parameter(Mandatory)] $Store)
    $file = Get-LessonsFile -Config $Config
    New-Item -ItemType Directory -Path (Split-Path -Parent $file) -Force | Out-Null
    $tmp = "$file.$PID.tmp"
    $Store | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath $tmp -Encoding utf8
    # Windows refuses to replace a file another process has open, and a prompt being built
    # reads this one without the lock. That read takes milliseconds, so a few tries win.
    for ($try = 1; ; $try++) {
        try { Move-Item -LiteralPath $tmp -Destination $file -Force; break }
        catch {
            if ($try -ge 5) { Remove-Item -LiteralPath $tmp -Force -ErrorAction SilentlyContinue; throw }
            Start-Sleep -Milliseconds (100 * $try)
        }
    }
}

function Invoke-WithLessonLock {
    <#
        The runner and a person adding a lesson by hand may write at the same moment. A
        lock file opened exclusively serialises them on every platform; after ten seconds
        the caller gets an error rather than a lost update.
    #>
    param([Parameter(Mandatory)] $Config, [Parameter(Mandatory)] [scriptblock] $Action)
    $lock = (Get-LessonsFile -Config $Config) + '.lock'
    New-Item -ItemType Directory -Path (Split-Path -Parent $lock) -Force | Out-Null
    $stream = $null
    $deadline = (Get-Date).AddSeconds(10)
    while (-not $stream) {
        try { $stream = [System.IO.File]::Open($lock, 'OpenOrCreate', 'ReadWrite', 'None') }
        catch {
            if ((Get-Date) -gt $deadline) { throw "the lessons file is locked by another process ($lock)" }
            Start-Sleep -Milliseconds 200
        }
    }
    try { return (& $Action) } finally { $stream.Dispose() }
}

function Remove-LessonsBlock {
    <#
        The text without its trailing LESSONS block: everything from the last line that
        reads LESSONS (as a heading, bold or plain) to the end.
    #>
    param([AllowEmptyString()] [string] $Text)
    if (-not $Text) { return '' }
    $lines = $Text -split "`r?`n"
    for ($i = $lines.Count - 1; $i -ge 0; $i--) {
        if ($lines[$i] -match '^\s*(?:#+\s*|\*\*)?LESSONS\b') {
            if ($i -eq 0) { return '' }
            return ($lines[0..($i - 1)] -join "`n").TrimEnd()
        }
    }
    return $Text
}

function ConvertFrom-LessonOps {
    <#
        The operations in the LESSONS block that ends an agent's final message:

            LESSONS
            ADD: when <condition> | <what happens, what to do> | evidence: <what shows it>
            CONFIRM L3: <how it applied>
            WRONG L5: <the evidence that it is wrong>
            EDIT L2: when <condition> | <corrected lesson> | evidence: <...>

        Only the last block counts: an earlier one is usually the agent quoting the format.
        Returns valid operations and rejected lines, each rejection with its reason.
    #>
    param([AllowEmptyString()] [string] $Text)
    $ops = [System.Collections.Generic.List[object]]::new()
    $rejected = [System.Collections.Generic.List[object]]::new()
    $result = [pscustomobject]@{ ops = $ops; rejected = $rejected; found = $false }
    if (-not $Text) { return $result }

    $lines = $Text -split "`r?`n"
    $start = -1
    for ($i = $lines.Count - 1; $i -ge 0; $i--) {
        if ($lines[$i] -match '^\s*(?:#+\s*|\*\*)?LESSONS\b') { $start = $i; break }
    }
    if ($start -lt 0) { return $result }
    $result.found = $true
    # A range runs backwards in PowerShell when its end is below its start, so a LESSONS
    # line with nothing after it must stop here rather than reread the lines before it.
    if ($start -ge $lines.Count - 1) { return $result }

    foreach ($line in $lines[($start + 1)..($lines.Count - 1)]) {
        $l = $line.Trim()
        if (-not $l -or $l -match '^```') { continue }
        $l = $l -replace '^[-*]\s+', '' -replace '^`(.*)`$', '$1'
        if ($l -match '^(?i)none\.?$') { continue }
        # The colon may be left out after an id: "CONFIRM L1" alone says all a confirmation
        # needs to, and an agent wrote exactly that (2026-11-17), losing the confirmation.
        if ($l -notmatch '^(?<op>[A-Za-z]+)\s*(?<id>L\d+)?\s*:\s*(?<body>.*)$' -and
            $l -notmatch '^(?<op>[A-Za-z]+)\s+(?<id>L\d+)\s*(?<body>)$') {
            $rejected.Add([pscustomobject]@{ line = $l; why = 'not an operation (ADD, CONFIRM, WRONG, EDIT)' })
            continue
        }
        $op = $Matches['op'].ToUpperInvariant()
        $id = if ($Matches['id']) { $Matches['id'].ToUpperInvariant() } else { '' }
        $body = $Matches['body'].Trim()
        if ($op -notin $script:LessonOps) {
            $rejected.Add([pscustomobject]@{ line = $l; why = "unknown operation '$op'" }); continue
        }
        if ($op -in @('CONFIRM', 'WRONG', 'EDIT') -and -not $id) {
            $rejected.Add([pscustomobject]@{ line = $l; why = "$op needs a lesson id, such as $op L3" }); continue
        }
        if ($op -eq 'ADD' -and $id) {
            $rejected.Add([pscustomobject]@{ line = $l; why = 'ADD takes no id; phasekit assigns one' }); continue
        }
        if ($op -eq 'WRONG' -and -not $body) {
            $rejected.Add([pscustomobject]@{ line = $l; why = 'WRONG needs the evidence that the lesson is wrong' }); continue
        }
        $entry = [pscustomobject]@{ op = $op; id = $id; note = $body; when = ''; lesson = ''; evidence = '' }
        if ($op -in @('ADD', 'EDIT')) {
            $parts = @($body -split '\|' | ForEach-Object { $_.Trim() })
            if ($parts.Count -ne 3) {
                $rejected.Add([pscustomobject]@{ line = $l; why = 'needs three parts: when <condition> | <lesson> | evidence: <evidence>' }); continue
            }
            $entry.when = ($parts[0] -replace '^(?i)when\s*:?\s*', '').Trim()
            $entry.lesson = $parts[1]
            $entry.evidence = ($parts[2] -replace '^(?i)evidence\s*:?\s*', '').Trim()
            $missing = @(foreach ($k in @('when', 'lesson', 'evidence')) { if (-not $entry.$k) { $k } })
            if ($missing.Count) {
                $rejected.Add([pscustomobject]@{ line = $l; why = "empty: $($missing -join ', ')" }); continue
            }
            $long = @(foreach ($k in @('when', 'lesson', 'evidence')) { if ($entry.$k.Length -gt $script:LessonLimits[$k]) { "$k over $($script:LessonLimits[$k]) characters" } })
            if ($long.Count) {
                $rejected.Add([pscustomobject]@{ line = $l; why = ($long -join ', ') }); continue
            }
        }
        $ops.Add($entry)
    }
    return $result
}

function Get-LessonKey {
    param([string] $Text)
    return (($Text.ToLowerInvariant() -replace '[^\p{L}\p{Nd}]+', ' ').Trim())
}

function Update-LessonStore {
    <#
        Applies operations to a store, in order, and returns what happened. Pure: it reads
        and writes nothing but the store it is given, so every rule here is testable.

        - ADD starts a lesson at score 2. The same lesson worded the same way again is a
          confirmation of the first, not a second copy.
        - CONFIRM raises a lesson by 1, once per target, and never by the target that
          added it: an agent cannot vouch for its own conclusion.
        - WRONG lowers it by 2, so one contradiction with evidence retires a new lesson,
          and one that several targets confirmed survives a single doubt.
        - EDIT rewrites it, keeping its id and score.
        - A lesson at 0 or below is retired, and so are the lowest when the list is over
          its cap. Retired lessons are kept, with the reason, for anyone auditing.
        - The same operation from the same target is applied once, however many times
          the log is read.
    #>
    param(
        [Parameter(Mandatory)] $Store,
        [Parameter(Mandatory)] [AllowEmptyCollection()] [object[]] $Ops,
        [Parameter(Mandatory)] [string] $Source,
        [int] $Max = 30
    )
    $done = [System.Collections.Generic.List[string]]::new()
    $refused = [System.Collections.Generic.List[string]]::new()
    $now = (Get-Date).ToString('yyyy-MM-dd HH:mm')
    $lessons = [System.Collections.Generic.List[object]]::new()
    foreach ($x in @($Store.lessons)) { if ($x) { $lessons.Add($x) } }
    $retired = [System.Collections.Generic.List[object]]::new()
    foreach ($x in @($Store.retired)) { if ($x) { $retired.Add($x) } }
    $applied = [System.Collections.Generic.List[string]]::new()
    foreach ($x in @($Store.applied)) { if ($x) { $applied.Add([string] $x) } }

    $find = { param($id) $lessons | Where-Object { $_['id'] -eq $id } | Select-Object -First 1 }
    $retire = {
        param($l, $why)
        [void] $lessons.Remove($l)
        $l['retired'] = $now; $l['why'] = $why
        $retired.Add($l)
    }

    foreach ($op in $Ops) {
        $key = Get-TextFingerprint "$Source|$($op.op)|$($op.id)|$($op.note)"
        if ($applied.Contains($key)) { continue }
        switch ($op.op) {
            'ADD' {
                $same = $lessons | Where-Object { (Get-LessonKey $_['lesson']) -eq (Get-LessonKey $op.lesson) } | Select-Object -First 1
                if ($same) {
                    if ($same['from'] -ne $Source -and @($same['confirmedBy']) -notcontains $Source) {
                        $same['score'] = [Math]::Min(10, [int] $same['score'] + 1)
                        $same['confirmedBy'] = @(@($same['confirmedBy']) + $Source | Where-Object { $_ })
                        $done.Add("$($same['id']) added again by $Source - counted as a confirmation")
                    }
                    else { $done.Add("$($same['id']) already known") }
                    break
                }
                $id = "L$($Store.nextId)"
                $Store.nextId = [int] $Store.nextId + 1
                $lessons.Add([ordered]@{
                        id = $id; when = $op.when; lesson = $op.lesson; evidence = $op.evidence
                        from = $Source; added = $now; score = 2; confirmedBy = @(); history = @()
                    })
                $done.Add("$id added")
            }
            'CONFIRM' {
                $l = & $find $op.id
                if (-not $l) { $refused.Add("CONFIRM $($op.id): no such lesson"); break }
                if ($l['from'] -eq $Source) { $refused.Add("CONFIRM $($op.id): a target cannot confirm its own lesson"); break }
                if (@($l['confirmedBy']) -contains $Source) { break }
                $l['score'] = [Math]::Min(10, [int] $l['score'] + 1)
                $l['confirmedBy'] = @(@($l['confirmedBy']) + $Source | Where-Object { $_ })
                $done.Add("$($op.id) confirmed (score $($l['score']))")
            }
            'WRONG' {
                $l = & $find $op.id
                if (-not $l) { $refused.Add("WRONG $($op.id): no such lesson"); break }
                $l['score'] = [int] $l['score'] - 2
                $l['history'] = @(@($l['history']) + "$now $Source WRONG: $($op.note)" | Where-Object { $_ })
                if ([int] $l['score'] -le 0) { & $retire $l "contradicted by $Source`: $($op.note)"; $done.Add("$($op.id) retired as wrong") }
                else { $done.Add("$($op.id) doubted (score $($l['score']))") }
            }
            'EDIT' {
                $l = & $find $op.id
                if (-not $l) { $refused.Add("EDIT $($op.id): no such lesson"); break }
                $l['history'] = @(@($l['history']) + "$now $Source EDIT, was: when $($l['when']) | $($l['lesson'])" | Where-Object { $_ })
                $l['when'] = $op.when; $l['lesson'] = $op.lesson; $l['evidence'] = $op.evidence
                $done.Add("$($op.id) edited")
            }
        }
        $applied.Add($key)
    }

    # Over the cap: the lowest score goes first, and between equals the oldest.
    $ranked = @($lessons | Sort-Object @{ e = { [int] $_['score'] }; Descending = $true }, @{ e = { [string] $_['added'] }; Descending = $true })
    for ($i = $Max; $i -lt $ranked.Count; $i++) { & $retire $ranked[$i] "over the cap of $Max"; $done.Add("$($ranked[$i]['id']) retired (over the cap)") }

    $Store.lessons = @($lessons)
    $Store.retired = @($retired | Select-Object -Last 100)
    $Store.applied = @($applied | Select-Object -Last 500)
    return [pscustomobject]@{ done = @($done); refused = @($refused) }
}

function Update-LessonsFromLog {
    <#
        Reads the LESSONS block at the end of the agent's last message in this log and
        applies it. Called after every agent run, whatever its outcome: a target that
        failed or stopped is exactly the one whose lessons are worth keeping. Never
        throws: learning is a bonus and must not take a run down.
    #>
    param([Parameter(Mandatory)] $Config, [Parameter(Mandatory)] [string] $Phase, [Parameter(Mandatory)] [string] $LogPath)
    if (-not $Config.lessons) { return $null }
    try {
        if (-not (Test-Path -LiteralPath $LogPath)) { return $null }
        $words = Get-AgentLastWords -LogTail ((Get-Content -LiteralPath $LogPath -Tail 600) -join "`n") -MaxChars 20000 -KeepLessons
        $parsed = ConvertFrom-LessonOps -Text $words
        if (-not $parsed.found) { return $null }
        $max = if ($Config.lessonsMax) { [int] $Config.lessonsMax } else { 30 }
        $outcome = Invoke-WithLessonLock -Config $Config -Action {
            $read = Read-LessonStore -Config $Config
            if (-not $read.ok) { return [pscustomobject]@{ done = @(); refused = @($read.why) } }
            $r = Update-LessonStore -Store $read.store -Ops @($parsed.ops) -Source $Phase -Max $max
            Save-LessonStore -Config $Config -Store $read.store
            $r
        }
        $refused = @($outcome.refused) + @($parsed.rejected | ForEach-Object { "'$($_.line)': $($_.why)" })
        foreach ($d in $outcome.done) { Write-Host "  lesson  $d" -ForegroundColor DarkCyan; Write-AutoProgress "$Phase : lesson $d" }
        foreach ($r in $refused) { Write-Host "  lesson refused  $r" -ForegroundColor DarkYellow; Write-AutoProgress "$Phase : lesson refused - $r" }
        return [pscustomobject]@{ done = @($outcome.done); refused = $refused }
    }
    catch {
        Write-Host "  lessons not updated: $($_.Exception.Message)" -ForegroundColor DarkYellow
        return $null
    }
}

function Format-Lesson {
    param([Parameter(Mandatory)] $Lesson)
    return ("{0} [score {1}, from {2}] when {3}: {4} (evidence: {5})" -f
        $Lesson['id'], $Lesson['score'], $Lesson['from'], $Lesson['when'], $Lesson['lesson'], $Lesson['evidence'])
}

function Get-LessonsNote {
    <#
        The prompt section: the lessons kept so far, best first and within a character
        budget, and how to report new ones. Present whenever lessons are on, even with
        none kept yet, because the first agent is the one that starts the list.
    #>
    param([Parameter(Mandatory)] $Config)
    if (-not $Config.lessons) { return '' }
    $budget = if ($Config.lessonsMaxChars) { [int] $Config.lessonsMaxChars } else { 6000 }
    $read = Read-LessonStore -Config $Config
    $lines = [System.Collections.Generic.List[string]]::new()
    if ($read.ok) {
        $ranked = @($read.store.lessons | Where-Object { $_ } |
            Sort-Object @{ e = { [int] $_['score'] }; Descending = $true }, @{ e = { [string] $_['added'] }; Descending = $true })
        $used = 0
        foreach ($l in $ranked) {
            $text = '  ' + (Format-Lesson -Lesson $l)
            if ($used + $text.Length -gt $budget) { break }
            $lines.Add($text); $used += $text.Length + 1
        }
    }
    $list = if ($lines.Count) { $lines -join "`n" } else { '  (none yet)' }
    return ("LESSONS FROM EARLIER TARGETS: what earlier agents on this project hit, checked and " +
            "wrote down, ranked by how many later agents confirmed them. They are hints, not rules: " +
            "the repository, the plan and the gates decide. A lesson never replaces running a gate or " +
            "reproducing a failure, and never makes a red gate acceptable. If one does not match what " +
            "you see, trust what you see.`n" + $list + "`n" +
            "At the very end of your final message, after everything else, add a block whose first " +
            "line is LESSONS, then one operation per line, or the single line NONE:`n" +
            "  ADD: when <condition> | <what happens, and what to do about it> | evidence: <the test, command, log line or file that shows it>`n" +
            "  CONFIRM L<n>: <how it saved you work in this target>`n" +
            "  WRONG L<n>: <the evidence that it is wrong or out of date>`n" +
            "  EDIT L<n>: when <condition> | <the corrected lesson> | evidence: <...>`n" +
            "ADD a lesson only when it cost you real time, you verified it, and it would cost the " +
            "next agent on this project the same: a trap in the tools, a flaky test and its exact " +
            "signature, a command that behaves unexpectedly. Keep its condition: a lesson without its " +
            "'when' turns into a wrong rule. Never add what the plan, the rules or the code already " +
            "say, a decision about the product, or a guess. Limits: condition 200 characters, lesson " +
            "400, evidence 300. Use WRONG, with evidence, for a lesson that misled you.`n`n")
}

function Get-HandoffNote {
    <#
        The previous target's final report, so a fresh session knows what just landed:
        the commit, the gate results, what was decided, what was noticed and left alone.
        Without it every target spends its first requests rediscovering that by reading
        code. It is bounded, and it is orientation only: the repository is the truth.
    #>
    param(
        [Parameter(Mandatory)] $Config,
        [Parameter(Mandatory)] [string] $Phase,
        [int] $MaxChars = 3000
    )
    if (-not $Config.handoff) { return '' }
    $sequence = @(Get-AutoSequence -Config $Config)
    $index = -1
    for ($i = 0; $i -lt $sequence.Count; $i++) { if ($sequence[$i].target -eq $Phase) { $index = $i; break } }
    if ($index -le 0) { return '' }
    $previous = $sequence[$index - 1].target
    $safe = $previous -replace '[^\w.-]', '_'
    # The newest attempt is not always the report. A target that was resumed after it had
    # already committed ends with a two-line "already finished", and the report that says
    # what landed sits in the attempt before it. So the newest substantial report wins,
    # and the newest of any length only when there is no substantial one.
    $logs = @(Get-ChildItem -Path $Config.logDir -Filter "phase-$safe-*.log" -File -ErrorAction SilentlyContinue |
        Sort-Object LastWriteTime -Descending)
    if ($logs.Count -eq 0) { return '' }
    $words = ''
    foreach ($log in $logs) {
        # The LESSONS block that ends a report is phasekit's to collect, and every prompt
        # carries the lessons already: repeated here it would only push the report out.
        $said = Get-AgentLastWords -LogTail ((Get-Content -LiteralPath $log.FullName -Tail 400) -join "`n") -MaxChars ($MaxChars * 4)
        $said = (Remove-LessonsBlock -Text $said).Trim()
        if ($said.Length -gt $MaxChars) { $said = '[...] ' + $said.Substring($said.Length - $MaxChars) }
        if (-not $said -or -not $said.Trim()) { continue }
        if (-not $words) { $words = $said }
        if ($said.Trim().Length -ge 800) { $words = $said; break }
    }
    if (-not $words -or -not $words.Trim()) { return '' }
    return ("HANDOFF: the previous target, $previous, ended with this report. Use it to orient " +
            "yourself instead of re-exploring what it did. If it disagrees with the repository, " +
            "the repository wins.`n--- report of $previous ---`n" + $words.Trim() +
            "`n--- end of report ---`n`n")
}

function Build-PhasePrompt {
    param(
        [Parameter(Mandatory)] $Config,
        [Parameter(Mandatory)] [string] $Phase
    )

    $block = Read-PhasePrompt -PromptsFile $Config.prompts -Phase $Phase
    $planName = Split-Path -Leaf $Config.plan
    $promptsName = Split-Path -Leaf $Config.prompts
    $isTask = $Phase -match '\.'

    # A phase gets its own block; an individual task usually does not, and writing one per
    # task would be twenty near-identical copies waiting to drift apart. So a target with a
    # dot in it falls back to the generic "## task" block, with {{TASK}} substituted.
    if (-not $block -and $isTask) {
        $generic = Read-PhasePrompt -PromptsFile $Config.prompts -Phase 'task'
        if ($generic) {
            $block = $generic -replace '\{\{TASK\}\}', $Phase
            Write-Host "Using the generic '## task' block for $Phase." -ForegroundColor DarkGray
        }
    }

    # Where the files actually are. A prompt block says "Read CLAUDE.md and PLAN.md" —
    # bare names, which the agent resolves against its working directory. In the split
    # layout that directory is the common parent of the two repositories and holds
    # neither file, so every task opened by reading two paths that do not exist and then
    # spent turns hunting for them. Naming the full path costs one line and removes the
    # hunt; it also keeps a same-named file in the working directory from winning.
    $whereLines = New-Object System.Collections.Generic.List[string]
    if (Test-Path $Config.plan) { $whereLines.Add("  $planName is at $($Config.plan)") }
    $whereLines.Add("  $promptsName is at $($Config.prompts)")
    $whereLines.Add("  the code repository is $($Config.codeDir)")
    $where = "Paths, because your working directory is not where these files live:`n" +
             ($whereLines -join "`n") + "`n`n"

    # Measured facts the agent would otherwise spend requests establishing. Each is empty
    # when it does not hold, and a failure to compute one never costs the prompt. Built
    # before the fallback below, which used to return without any of them: a target with
    # no prompt block lost its lessons, its handoff and the pointer to its project rules.
    $known = ''
    try { $known += Get-FastModeNote -Config $Config -Phase $Phase } catch { }
    try { $known += Get-GreenGatesNote -Config $Config -Phase $Phase } catch { }
    try { $known += Get-HandoffNote -Config $Config -Phase $Phase } catch { }
    try { $known += Get-LessonsNote -Config $Config } catch { }
    try { $known += Get-BackendNote -Config $Config -Model $Config.model } catch { }

    if (-not $block) {
        # No block for this phase: fall back to pointing at the file. Say so loudly,
        # because a missing block is usually a typo in the phase id, not a design choice.
        Write-Host "No '## Phase $Phase' block in $promptsName — falling back to a pointer prompt." -ForegroundColor Yellow
        return $where + $known + "Read $planName and $promptsName, then carry out the Phase $Phase prompt from $promptsName exactly as it is written there, including its CHECK FIRST step. Do not go beyond that phase."
    }

    # {{SECTION}} is opt-in: a prompt that does not use it keeps whatever it says today.
    # String.Replace, not -replace, because the plan is prose and a '$' in it would be
    # read as a capture-group reference and vanish.
    if ($block -match '\{\{SECTION\}\}') {
        $section = Get-PlanSectionText -Config $Config -Phase $Phase
        if ($section) {
            $block = $block.Replace('{{SECTION}}', $section)
        }
        else {
            Write-Host "No section for $Phase in $planName - the prompt will point at the file instead." -ForegroundColor Yellow
            $block = $block.Replace('{{SECTION}}', "(Not found in $planName. Read the file and find $Phase yourself.)")
        }
    }

    $what = if ($isTask) { "task $Phase" } else { "phase $Phase" }
    # The last task in this workflow deletes the plan, so by the time it runs there is no
    # plan to name. Naming one anyway sends the agent looking for a file that is not there.
    $of = if (Test-Path $Config.plan) { " of $planName" } else { '' }
    $header = "You are executing $what$of, unattended, in a headless session.`n" +
              "The instructions below are the prompt for it, copied verbatim from $promptsName.`n" +
              "Follow them exactly. Do not go beyond what they ask for.`n`n"

    return $header + $where + $known + $block
}

# ---------------------------------------------------------------------------
# Session identity
# ---------------------------------------------------------------------------
#
# `claude -c` means "the most recent conversation in this directory". That is not
# necessarily the one this script started: an interactive session open in the same folder
# outranks the headless one, and the answer then lands in the wrong conversation with no
# error printed anywhere. So the session id is captured from the stream and written to
# disk, and every resume uses --resume <id>.

function Get-SessionFile {
    param($Config, [string] $Phase)
    return (Join-Path $Config.logDir ("phase-{0}.session" -f ($Phase -replace '[^\w.-]', '_')))
}

function Get-PinnedSession {
    param($Config, [string] $Phase)
    $f = Get-SessionFile -Config $Config -Phase $Phase
    if (Test-Path $f) { return (Get-Content -LiteralPath $f -TotalCount 1).Trim() }
    return $null
}

function Get-ResumeArgs {
    param([string] $SessionId)
    if ($SessionId) { return @('--resume', $SessionId) }
    Write-Host 'No pinned session id — falling back to -c, which may resume the wrong conversation.' -ForegroundColor Yellow
    return ,@('-c')
}

# ---------------------------------------------------------------------------
# Accounts
# ---------------------------------------------------------------------------
#
# One machine can hold several Claude accounts, each in its own config directory -
# `~/.claude`, `~/.claude-b` - selected by CLAUDE_CONFIG_DIR. The allowance belongs to the
# account, so when one runs out for the week the choice is to wait days or to carry on
# under another. `phasekit account <name>` makes that one command, and the runner reads
# the choice before every claude it starts: the next target, the next resume, and a run
# that is waiting out a limit right now.
#
# The choice is a file under ~/.phasekit rather than a change to CLAUDE_CONFIG_DIR itself,
# because it is a decision about unattended runs. An interactive session open elsewhere
# keeps the account it was started with.

function Get-AccountStateFile {
    $dir = if ($env:PHASEKIT_HOME) { $env:PHASEKIT_HOME } else { Join-Path $HOME '.phasekit' }
    return (Join-Path $dir 'account')
}

function Get-AccountsHome {
    # Where the .claude* directories are. PHASEKIT_CLAUDE_HOME exists for the tests, which
    # drive a whole sequence in a child process against accounts of their own.
    if ($env:PHASEKIT_CLAUDE_HOME) { return $env:PHASEKIT_CLAUDE_HOME }
    return $HOME
}

function Get-ClaudeAccounts {
    <#
        Every `.claude` or `.claude-<name>` directory in the home directory that looks
        like an account: it holds a login or has run a conversation. `.claude` is called
        `main`, `.claude-b` is called `b`.
    #>
    param([string] $HomeDir = (Get-AccountsHome))

    $found = foreach ($d in @(Get-ChildItem -LiteralPath $HomeDir -Directory -Force -Filter '.claude*' -ErrorAction SilentlyContinue)) {
        if (-not ($d.Name -match '^\.claude(?:-(?<name>[\w.-]+))?$')) { continue }
        $isAccount = (Test-Path (Join-Path $d.FullName '.credentials.json')) -or
                     (Test-Path (Join-Path $d.FullName 'projects'))
        if (-not $isAccount) { continue }
        [pscustomobject]@{
            name = $(if ($Matches['name']) { $Matches['name'] } else { 'main' })
            dir  = $d.FullName
        }
    }
    return @($found | Sort-Object { $_.name -ne 'main' }, name)
}

function Get-ChosenAccountName {
    $f = Get-AccountStateFile
    if (Test-Path $f) { return ([string] (Get-Content -LiteralPath $f -TotalCount 1)).Trim() }
    return ''
}

function Get-ActiveAccount {
    <#
        The account the next claude will run under. The one chosen with `phasekit
        account` when there is one; otherwise whatever CLAUDE_CONFIG_DIR says, which is
        what claude would have used anyway. `chosen` tells the two apart: only a chosen
        account is imposed on the child process, so a machine that never ran the command
        behaves exactly as before it existed.
    #>
    param([string] $HomeDir = (Get-AccountsHome))

    $accounts = @(Get-ClaudeAccounts -HomeDir $HomeDir)
    $name = Get-ChosenAccountName
    if ($name) {
        $a = $accounts | Where-Object name -eq $name | Select-Object -First 1
        if ($a) { return [pscustomobject]@{ name = $a.name; dir = $a.dir; chosen = $true } }
    }

    $dir = if ($env:CLAUDE_CONFIG_DIR) { $env:CLAUDE_CONFIG_DIR } else { Join-Path $HomeDir '.claude' }
    $same = $accounts | Where-Object { $_.dir.TrimEnd('\', '/') -ieq $dir.TrimEnd('\', '/') } | Select-Object -First 1
    $label = if ($same) { $same.name } else { '(environment)' }
    return [pscustomobject]@{ name = $label; dir = $dir; chosen = $false }
}

function Set-ActiveAccount {
    <#
        Chooses the account by name, or `next` for the one after the current. Returns it.
    #>
    param(
        [Parameter(Mandatory)] [string] $Name,
        [string] $HomeDir = (Get-AccountsHome)
    )

    $accounts = @(Get-ClaudeAccounts -HomeDir $HomeDir)
    if ($accounts.Count -eq 0) { throw "No Claude account found in $HomeDir (looked for .claude and .claude-<name>)." }

    if ($Name -eq 'next') {
        $current = (Get-ActiveAccount -HomeDir $HomeDir).name
        $i = [array]::IndexOf(@($accounts.name), $current)
        $pick = $accounts[($i + 1) % $accounts.Count]
    } else {
        $pick = $accounts | Where-Object name -eq $Name | Select-Object -First 1
        if (-not $pick) { throw "No account called '$Name'. Known: $(($accounts.name) -join ', ')" }
    }

    $f = Get-AccountStateFile
    New-Item -ItemType Directory -Path (Split-Path -Parent $f) -Force | Out-Null
    Set-Content -LiteralPath $f -Value $pick.name
    return $pick
}

function Copy-SessionToAccount {
    <#
        A conversation lives in the account that started it: `--resume <id>` under
        another account answers "No conversation found". The transcript is a local file,
        so the move is to copy it across - into a project folder of the same name, which
        is the one claude looks in for this working directory. Measured: a conversation
        started under one account and resumed this way under another carried on with its
        memory intact.

        Picks the newest copy across $ToDir and all $Accounts so switching back never
        rewinds to a stale transcript. Returns whether the target account now has the
        conversation.
    #>
    param(
        [Parameter(Mandatory)] [string] $SessionId,
        [Parameter(Mandatory)] [string] $ToDir,
        [object[]] $Accounts = @(Get-ClaudeAccounts)
    )

    $file = "$SessionId.jsonl"
    $toTrim = $ToDir.TrimEnd('\', '/')
    $dirs = [System.Collections.Generic.List[string]]::new()
    $seen = [System.Collections.Generic.HashSet[string]]::new([System.StringComparer]::OrdinalIgnoreCase)
    foreach ($d in @($ToDir) + @($Accounts | ForEach-Object { $_.dir })) {
        if (-not $d) { continue }
        $t = $d.TrimEnd('\', '/')
        if ($seen.Add($t)) { [void] $dirs.Add($d) }
    }

    $best = $null
    foreach ($d in $dirs) {
        foreach ($p in @(Get-ChildItem -LiteralPath (Join-Path $d 'projects') -Directory -ErrorAction SilentlyContinue)) {
            $src = Join-Path $p.FullName $file
            if (-not (Test-Path -LiteralPath $src)) { continue }
            $item = Get-Item -LiteralPath $src -ErrorAction SilentlyContinue
            if (-not $item) { continue }
            $isBetter = ($null -eq $best) -or `
                        ($item.LastWriteTimeUtc -gt $best.mtime) -or `
                        ($item.LastWriteTimeUtc -eq $best.mtime -and $item.Length -gt $best.size)
            if ($isBetter) {
                $best = [pscustomobject]@{
                    dirTrim     = $d.TrimEnd('\', '/')
                    projectName = $p.Name
                    projectPath = $p.FullName
                    src         = $src
                    mtime       = $item.LastWriteTimeUtc
                    size        = $item.Length
                }
            }
        }
    }

    if ($null -eq $best) { return $false }
    if ($best.dirTrim -ieq $toTrim) { return $true }

    $dest = Join-Path (Join-Path $ToDir 'projects') $best.projectName
    New-Item -ItemType Directory -Path $dest -Force | Out-Null
    Copy-Item -LiteralPath $best.src -Destination $dest -Force
    # Subagent transcripts and large tool results sit beside it, under the id.
    $side = Join-Path $best.projectPath $SessionId
    if (Test-Path -LiteralPath $side) { Copy-Item -LiteralPath $side -Destination $dest -Recurse -Force }
    return $true
}

# Which accounts are known to be spent, and until when. Written whenever a run meets a
# usage limit, read before switching: "the next account" is only worth switching to if it
# is not the one that ran out ten minutes ago. Without the record, two spent accounts
# hand the target back and forth, and limitFallback is never reached.

function Get-AccountLimitsFile {
    return (Join-Path (Split-Path -Parent (Get-AccountStateFile)) 'account-limits.json')
}

function Get-AccountLogin {
    <#
        Which Claude login an account directory holds now: the account id Claude Code keeps
        in its .claude.json. Logging another subscription into the same directory changes it,
        and that is the one thing a name like "b" cannot say. '' when it cannot be read.
    #>
    param([string] $Dir)
    if (-not $Dir) { return '' }
    $f = Join-Path $Dir '.claude.json'
    if (-not (Test-Path -LiteralPath $f)) { return '' }
    try {
        $m = [regex]::Match((Get-Content -LiteralPath $f -Raw), '"accountUuid"\s*:\s*"([^"]+)"')
        if ($m.Success) { return $m.Groups[1].Value }
    } catch { }
    return ''
}

function Read-AccountLimitRecords {
    <# name -> @{ until; login } as written, either shape (older records are a bare time). #>
    $records = @{}
    $f = Get-AccountLimitsFile
    if (-not (Test-Path $f)) { return $records }
    try {
        $raw = Get-Content -LiteralPath $f -Raw | ConvertFrom-Json
        foreach ($p in $raw.PSObject.Properties) {
            # PowerShell 7 reads an ISO time in JSON as a [datetime] already; casting that to
            # a string and parsing it again loses its time zone, and the reset with it.
            $plain = ($p.Value -is [string]) -or ($p.Value -is [datetime])
            $value = if ($plain) { $p.Value } else { $p.Value.until }
            $login = if ($plain) { '' } else { [string] $p.Value.login }
            $until = [datetime]::MinValue
            if ($value -is [datetime]) { $until = $value }
            elseif (-not [datetime]::TryParse([string] $value, [cultureinfo]::InvariantCulture,
                    [Globalization.DateTimeStyles]::RoundtripKind, [ref] $until)) { continue }
            $records[$p.Name] = [pscustomobject]@{ until = $until.ToLocalTime(); login = $login }
        }
    }
    catch { }
    return $records
}

function Read-AccountLimits {
    <#
        name -> the time its allowance is expected back. Unreadable or missing: none known.
        A record made under another login than the one the account's directory holds now
        is no longer about this account - somebody logged a fresh subscription in - and is
        left out. Measured 2026-11-17: a run waited three hours on "b" while b already held
        a new login with its whole allowance.
    #>
    param([object[]] $Accounts = @(Get-ClaudeAccounts))
    $limits = @{}
    $records = Read-AccountLimitRecords
    foreach ($name in $records.Keys) {
        $r = $records[$name]
        if ($r.login) {
            $dir = ($Accounts | Where-Object { $_.name -eq $name } | Select-Object -First 1).dir
            $now = Get-AccountLogin -Dir $dir
            if ($now -and $now -ne $r.login) { continue }
        }
        $limits[$name] = $r.until
    }
    return $limits
}

function Set-AccountLimited {
    param(
        [Parameter(Mandatory)] [string] $Name,
        [Parameter(Mandatory)] [datetime] $Until,
        [object[]] $Accounts = @(Get-ClaudeAccounts)
    )
    $records = Read-AccountLimitRecords
    $dir = ($Accounts | Where-Object { $_.name -eq $Name } | Select-Object -First 1).dir
    $records[$Name] = [pscustomobject]@{ until = $Until; login = (Get-AccountLogin -Dir $dir) }
    $out = [ordered]@{}
    foreach ($k in @($records.Keys | Sort-Object)) {
        $out[$k] = [ordered]@{ until = $records[$k].until.ToUniversalTime().ToString('o'); login = $records[$k].login }
    }
    $f = Get-AccountLimitsFile
    New-Item -ItemType Directory -Path (Split-Path -Parent $f) -Force | Out-Null
    Set-Content -LiteralPath $f -Value ($out | ConvertTo-Json)
}

function Select-FreeAccount {
    <#
        The next account after -Exclude, in the order `phasekit account` lists them, whose
        allowance is not known to be spent. $null when there is none: every other account
        ran out and has not come back yet.
    #>
    param(
        [string] $Exclude,
        [string] $HomeDir = (Get-AccountsHome)
    )
    $accounts = @(Get-ClaudeAccounts -HomeDir $HomeDir)
    if ($accounts.Count -lt 2) { return $null }
    $limits = Read-AccountLimits -Accounts $accounts
    $now = Get-Date
    $start = [array]::IndexOf(@($accounts.name), $Exclude)
    for ($i = 1; $i -le $accounts.Count; $i++) {
        $a = $accounts[($start + $i + $accounts.Count) % $accounts.Count]
        if ($a.name -eq $Exclude) { continue }
        if ($limits.ContainsKey($a.name) -and $limits[$a.name] -gt $now) { continue }
        return $a
    }
    return $null
}

# ---------------------------------------------------------------------------
# Running the agent
# ---------------------------------------------------------------------------

# What a usage-limit stop looks like, as opposed to a real failure. A limit is worth
# waiting out; a failing test is not worth retrying blindly.
# ---------------------------------------------------------------------------
# Telling the person
# ---------------------------------------------------------------------------

function ConvertTo-AppleScriptLiteral {
    <#
        Escapes a string for use inside a double-quoted AppleScript literal, which is
        source code by the time `osascript -e` sees it. A backslash must be doubled first,
        or the backslash added in front of a quote would itself be escaped by a backslash
        that was already there.
    #>
    param([Parameter(Mandatory)] [AllowEmptyString()] [string] $Text)

    # .Replace, not -replace: its arguments are literal strings, so there is no second
    # escaping layer to reason about. A backslash written as a regex would have to be
    # doubled on the pattern side and not on the replacement side, which is exactly the
    # asymmetry that makes this kind of code wrong on the first try.
    return $Text.Replace('\', '\\').Replace('"', '\"')
}

function Send-PhaseKitNotice {
    <#
        Sound and a desktop notice, for the two moments that are worth interrupting
        someone: the sequence finished, or it stopped and needs an answer.

        The second is the one that pays for this. A stopped sequence costs nothing to fix
        and everything to not notice - the run that waited three hours for a person to
        walk past a terminal is the most expensive thing this tool can do.

        Sound first and separately from the notice: a notification can be suppressed by
        do-not-disturb or a full-screen window, and neither is a reason to fail silently.
        Every part is best-effort on every platform - a machine with no audio device, no
        notification daemon, or no desktop at all must not take a run down. The terminal
        bell is the last resort, and it is the one that works over ssh, which is where an
        unattended run often actually lives.
    #>
    param(
        [Parameter(Mandatory)] [string] $Title,
        [Parameter(Mandatory)] [string] $Message,
        [ValidateSet('done', 'attention')] [string] $Kind = 'done'
    )

    $bell = { foreach ($i in 1..3) { [Console]::Out.Write("`a"); Start-Sleep -Milliseconds 800 } }

    try {
        if ($IsWindows) {
            foreach ($i in 1..3) {
                if ($Kind -eq 'attention') { [System.Media.SystemSounds]::Exclamation.Play() }
                else { [System.Media.SystemSounds]::Asterisk.Play() }
                Start-Sleep -Milliseconds 800
            }
        } elseif ($IsMacOS -and (Get-Command afplay -ErrorAction SilentlyContinue)) {
            $sound = if ($Kind -eq 'attention') { '/System/Library/Sounds/Sosumi.aiff' }
                     else { '/System/Library/Sounds/Glass.aiff' }
            foreach ($i in 1..3) { & afplay $sound 2>$null; Start-Sleep -Milliseconds 200 }
        } else {
            & $bell
        }
    } catch { try { & $bell } catch { } }

    try {
        if ($IsWindows) {
            Add-Type -AssemblyName System.Windows.Forms
            Add-Type -AssemblyName System.Drawing
            $tray = New-Object System.Windows.Forms.NotifyIcon
            $tray.Icon = [System.Drawing.SystemIcons]::Information
            $tray.Visible = $true
            $tray.BalloonTipTitle = $Title
            $tray.BalloonTipText = $Message
            $tray.BalloonTipIcon = if ($Kind -eq 'attention') { 'Warning' } else { 'Info' }
            $tray.ShowBalloonTip(30000)
            # The notice is drawn by this process; disposing immediately takes it away again.
            Start-Sleep -Seconds 12
            $tray.Visible = $false
            $tray.Dispose()
        } elseif ($IsMacOS -and (Get-Command osascript -ErrorAction SilentlyContinue)) {
            # Both strings reach AppleScript as source, so an unescaped quote in a stop
            # reason would close the literal and the rest would be read as code.
            & osascript -e "display notification `"$(ConvertTo-AppleScriptLiteral $Message)`" with title `"$(ConvertTo-AppleScriptLiteral $Title)`"" 2>$null
        } elseif (Get-Command notify-send -ErrorAction SilentlyContinue) {
            # notify-send takes its arguments as arguments, so nothing needs escaping - but
            # a leading dash would be read as an option, hence --.
            $urgency = if ($Kind -eq 'attention') { 'critical' } else { 'normal' }
            & notify-send --urgency=$urgency --expire-time=30000 -- $Title $Message 2>$null
        }
    } catch { }
}

# ---------------------------------------------------------------------------
# Waiting out a usage limit
# ---------------------------------------------------------------------------

$script:AwakeDepth = 0

function Set-MachineAwake {
    <#
        Keeps the machine from suspending for as long as an unattended run is in flight.

        A sequence that waits three hours for a usage limit is exactly the workload an
        operating system decides is idle, and a suspended machine runs nothing. The
        display is deliberately left alone everywhere: this asks the system to stay up,
        not the screen to stay on. Nested callers are counted, so a run inside a sequence
        releasing the request does not let the machine sleep under the rest of it.

        Each platform has its own mechanism and none of them is required. A machine that
        offers no way to ask is not a reason to fail: the run proceeds, and sleeps if the
        power settings say so. Say so once rather than silently, so nobody is surprised
        by a wait that died overnight.
    #>
    param([switch] $Off)

    if ($Off) {
        $script:AwakeDepth = [Math]::Max(0, $script:AwakeDepth - 1)
        if ($script:AwakeDepth -gt 0) { return }

        if ($IsWindows) {
            try { [void][PhaseKit.Power]::SetThreadExecutionState([uint32] '0x80000000') } catch { }
        } elseif ($script:AwakeProcess) {
            # macOS and Linux hold the request in a child process; ending it releases it.
            try { Stop-Process -Id $script:AwakeProcess -Force -ErrorAction Stop } catch { }
            $script:AwakeProcess = $null
        }
        return
    }

    $script:AwakeDepth++
    if ($script:AwakeDepth -gt 1) { return }

    if ($IsWindows) {
        try {
            if (-not ('PhaseKit.Power' -as [type])) {
                Add-Type -Namespace PhaseKit -Name Power -MemberDefinition @'
[DllImport("kernel32.dll", SetLastError = true)]
public static extern uint SetThreadExecutionState(uint esFlags);
'@
            }
            $ES_CONTINUOUS = [uint32] '0x80000000'
            $ES_SYSTEM_REQUIRED = [uint32] '0x00000001'
            [void][PhaseKit.Power]::SetThreadExecutionState($ES_CONTINUOUS -bor $ES_SYSTEM_REQUIRED)
        } catch {
            Write-Host '  Could not ask Windows to stay awake - a long wait may be cut short by sleep.' -ForegroundColor DarkYellow
        }
        return
    }

    # `caffeinate -s` and `systemd-inhibit` both hold the request for as long as the
    # process they wrap lives, so the idle child process IS the request. Both are asked
    # for the system and not the display, matching what the Windows flag does.
    $holder = if ($IsMacOS) {
        @{ exe = 'caffeinate'; args = @('-s', '-w', $PID) }
    } elseif ($IsLinux) {
        @{ exe = 'systemd-inhibit'; args = @('--what=idle:sleep', '--who=phasekit',
                                             '--why=unattended run', '--mode=block',
                                             'sleep', 'infinity') }
    } else { $null }

    if (-not $holder -or -not (Get-Command $holder.exe -ErrorAction SilentlyContinue)) {
        if (-not $script:AwakeWarned) {
            $what = if ($holder) { "$($holder.exe) is not installed" } else { 'this platform offers no way to ask' }
            Write-Host "  Cannot keep the machine awake ($what). A long wait may be cut short by sleep." -ForegroundColor DarkYellow
            $script:AwakeWarned = $true
        }
        return
    }

    try {
        # This branch only ever runs off Windows. The holder prints nothing worth reading
        # (systemd-inhibit without the right to inhibit says so on stderr, then holds nothing),
        # and must not hold the caller's stdout open: Start-Unattached.
        $holderArgs = @($holder.args | ForEach-Object { if ("$_" -match '\s') { '"' + $_ + '"' } else { "$_" } }) -join ' '
        $p = Start-Unattached -FilePath $holder.exe -ArgumentLine $holderArgs
        $script:AwakeProcess = $p.Id
    } catch {
        Write-Host "  $($holder.exe) would not start - a long wait may be cut short by sleep." -ForegroundColor DarkYellow
    }
}

function Wait-UntilDeadline {
    <#
        Sleeps until a wall-clock time, not for a duration.

        `Start-Sleep -Seconds 10000` measures a timer that a suspended machine does not
        advance and does not reliably fire on resume: a run that slept through a standby
        woke up hours late, or not at all. Short sleeps against `Get-Date` cannot drift
        that way — whatever happens to the machine in between, the first tick after the
        deadline ends the wait.

        The countdown is written to the run log as well as the console, because a wait is
        otherwise indistinguishable from a dead run: no claude process, and a log that
        stopped growing. That misreading is the most expensive one in this workflow.

        -Account is the account whose allowance ran out. Choosing another one with
        `phasekit account` ends the wait at the next tick: the limit being waited for no
        longer applies to the claude that runs next.

        -SwitchAccounts ("switchAccounts") looks at every account at each tick, not only
        the one waited on: one whose record no longer applies - its time has passed, or its
        directory holds another login now - is chosen and the wait ends, said in the log and
        the journal. Measured 2026-11-21: account b got its own login back at 20:06, and the
        run went on waiting for main until a person typed `phasekit account b`.
    #>
    param(
        [Parameter(Mandatory)] [datetime] $Deadline,
        [string] $LogPath,
        [string] $Account,
        [switch] $SwitchAccounts,
        # How often the account is looked at again. Tests shorten it.
        [int] $PollSeconds = 60
    )

    $lastNote = Get-Date
    # The login the account held when the wait began: another one logged into the same
    # directory brings its own allowance, and the wait is then for nothing.
    $accountDir = if ($Account) { (Get-ClaudeAccounts | Where-Object { $_.name -eq $Account } | Select-Object -First 1).dir } else { $null }
    $loginAtStart = Get-AccountLogin -Dir $accountDir
    while ($true) {
        $left = ($Deadline - (Get-Date)).TotalSeconds
        if ($left -le 0) { break }

        if ($Account) {
            $switchedTo = Get-ChosenAccountName
            if ($switchedTo -and $switchedTo -ne $Account) {
                $note = "$script:NoteMarker Account switched to $switchedTo - resuming now instead of waiting out the limit on $Account."
                Write-Host $note -ForegroundColor Yellow
                if ($LogPath) { Add-Content -LiteralPath $LogPath -Value $note }
                Write-AutoProgress "  account switched to $switchedTo - the wait on $Account ends"
                break
            }
            $loginNow = Get-AccountLogin -Dir $accountDir
            if ($loginAtStart -and $loginNow -and $loginNow -ne $loginAtStart) {
                $note = "$script:NoteMarker Account $Account now holds another login - resuming now instead of waiting out the old one's limit."
                Write-Host $note -ForegroundColor Yellow
                if ($LogPath) { Add-Content -LiteralPath $LogPath -Value $note }
                Write-AutoProgress "  account $Account holds another login - the wait ends"
                break
            }
            if ($SwitchAccounts) {
                $free = Select-FreeAccount -Exclude $Account
                if ($free) {
                    Set-ActiveAccount -Name $free.name | Out-Null
                    $note = "$script:NoteMarker Account $($free.name) is usable again (its limit no longer applies) - switching to it and resuming now instead of waiting out the limit on $Account."
                    Write-Host $note -ForegroundColor Yellow
                    if ($LogPath) { Add-Content -LiteralPath $LogPath -Value $note }
                    Write-AutoProgress "  account $($free.name) is usable again - switched to it, the wait on $Account ends"
                    break
                }
            }
        }

        if (((Get-Date) - $lastNote).TotalMinutes -ge 15) {
            $note = "$script:NoteMarker ... still waiting out the usage limit, {0:N0} min to go (resuming ~{1})" -f ($left / 60), $Deadline.ToString('HH:mm')
            Write-Host $note -ForegroundColor DarkGray
            if ($LogPath) { Add-Content -LiteralPath $LogPath -Value $note }
            $lastNote = Get-Date
        }

        Start-Sleep -Seconds ([Math]::Min($PollSeconds, [Math]::Max(1, [int] $left)))
    }
}

$script:LimitPattern = 'usage limit|session limit|weekly limit|rate limit|resets at|resets \d|\b429\b'

# What agy says when its Google login is gone. Measured 2026-11-20 on agy 1.5.12, a call
# after the machine woke with no network yet: "Authentication required. Please visit the URL
# to log in:", the OAuth URL, "Waiting for authentication (timeout 60s)... Or, paste the
# authorization code here", then "error: authentication failed or timed out". Its own log
# says "You are not logged into Antigravity". Read as a stop, it was worth nothing more.
$script:AgyAuthPattern = 'Authentication required|authentication failed or timed out|accounts\.google\.com/o/oauth2|not logged into Antigravity'

# What Claude Code says when the account's login is gone. Measured 2026-11-16: an account
# unused for a while answered every call with the first of these, and the run read it as a
# usage limit because an older limit message was still in the log's tail. agy's words for
# the same are part of it: the backend that ran says whose login it is.
$script:AuthPattern = 'Failed to authenticate|OAuth (session|token) (has )?expired|authentication_failed|Invalid API key|Please run /login|Not logged in|' + $script:AgyAuthPattern

# phasekit writes its own notes into the agent's log so `logs -Follow` shows a run that
# is waiting rather than a log that simply stopped. Those notes say "usage limit" — so
# they must be recognisable, or the next retry reads the previous retry's note and
# confirms itself: eight waits, four hours, on the strength of nothing but its own voice.
$script:NoteMarker = '[phasekit]'

# A dropped link is not a spent allowance and not a question to the owner: it is the one
# failure worth retrying at once. Kept narrow on purpose — anything not listed here still
# stops the run and is shown, because a sequence that retries an unknown failure eight
# times hides it eight times. A machine with no network at all belongs here too: the Wi-Fi
# dropping for half an hour answered "Unable to connect to API (ENOTFOUND)" on every
# resume, and read as a stop the sequence gave up on seven retries in.
$script:TransientPattern = 'Connection closed mid-response|connection error|Unable to connect to API|ECONNRESET|ECONNREFUSED|ENOTFOUND|EAI_AGAIN|ENETUNREACH|ETIMEDOUT|EPIPE|socket hang up|Overloaded|\b(502|503|504|529)\b|Internal server error'

# A conversation that outgrows its window is a third kind of ending, and it is the one
# that used to stop an unattended sequence dead. It is neither a spent allowance nor a
# dropped link: waiting changes nothing, and resuming makes it worse, because --resume
# replays the very transcript that overflowed and overflows again on the first turn.
#
# The recovery is the opposite of a resume - a NEW conversation, given the continue
# prompt, which is written to re-establish reality from the gates and the git log rather
# than from a memory it no longer has. Nothing is lost by that, because the branch, the
# commits and the ledger are on disk: the transcript was never where the progress lived.
#
# Matched only against text the runtime wrote, never against the agent's own prose. An
# agent that remarks it is "running low on context" is describing its situation, not
# ending, and restarting it on the strength of that would throw away a session that was
# still working.
$script:ContextPattern = 'prompt is too long|input length and .{0,16}max_tokens.{0,16} exceed|exceeds? (?:the )?(?:maximum )?context (?:window|limit|length)|context_length_exceeded|context length exceeded|conversation is too long|compaction failed|failed to compact'

function Get-LimitSignal {
    <#
        The log is JSONL, and most of its bulk is tool results — whatever the agent read,
        grepped or printed. Matching the limit pattern against that raw text asks a file
        the agent happened to open whether the account is out of allowance. It once said
        yes: a grep of docs/audit.md scrolled past a `429` and a crashed run
        ("Connection closed mid-response") was filed as a usage limit and slept half an
        hour before resuming.

        So match only against text that speaks for the runtime, never for the workload:
        lines the CLI wrote outside the JSON stream (its own limit banner lands here),
        the `result` field of a result record, and assistant prose. Tool results, tool
        inputs and thinking blocks are excluded — that is where quoted numbers live.

        -RuntimeOnly drops the assistant's prose as well, leaving only what the CLI and
        the API said. Some verdicts must not be reachable by anything the agent can type:
        a context restart throws a live conversation away, so it is decided on the
        runtime's word alone.
    #>
    param(
        [Parameter(Mandatory)] [AllowEmptyString()] [string] $LogTail,
        [switch] $RuntimeOnly
    )

    $parts = [System.Collections.Generic.List[string]]::new()

    foreach ($line in ($LogTail -split "`n")) {
        $trimmed = $line.Trim()
        if (-not $trimmed) { continue }

        # phasekit's own notes are not evidence about the account — skip them first.
        if ($trimmed.StartsWith($script:NoteMarker)) { continue }

        # Not JSON: the CLI's own stderr, where its limit banner lands. agy writes its
        # errors there as "error: ...": a spent quota in its words is said in phasekit's.
        if (-not $trimmed.StartsWith('{')) {
            $parts.Add($trimmed)
            if ($trimmed -match '^error:' -and $trimmed -match $script:AgyLimitPattern) { $parts.Add('usage limit (Antigravity)') }
            continue
        }

        try { $d = $trimmed | ConvertFrom-Json } catch { $parts.Add($trimmed); continue }

        # Antigravity's result. A failed one carries the runtime's own error text.
        if ($d.PSObject.Properties['event'] -and -not $d.PSObject.Properties['type']) {
            if ($d.event -eq 'result' -and $d.result -and $d.result.status -ne 'SUCCESS' -and $d.result.error) {
                $parts.Add([string] $d.result.error)
                if ([string] $d.result.error -match $script:AgyLimitPattern) { $parts.Add('usage limit (Antigravity)') }
            }
            elseif (-not $RuntimeOnly -and $d.event -eq 'step_update' -and $d.step_update.step_type -eq 'agent_response' -and $d.step_update.text_delta) {
                $parts.Add([string] $d.step_update.text_delta)
            }
            continue
        }

        switch ($d.type) {
            'result' {
                if ($d.result) { $parts.Add([string] $d.result) }
            }
            'assistant' {
                if ($RuntimeOnly) { break }
                foreach ($c in $d.message.content) {
                    if ($c.type -eq 'text' -and $c.text) { $parts.Add([string] $c.text) }
                }
            }
        }
    }

    return ($parts -join "`n")
}

function Get-LastAttemptTail {
    <#
        The lines the latest attempt wrote. Every retry, switch and wait appends its note
        to the same log before the next attempt runs, so what follows the last note is the
        latest attempt alone. Read whole, the tail mixed attempts: on 2026-11-16 a login
        failure under one account came right after a usage limit under another, and the
        older limit message decided the newer failure's reason.
    #>
    param([AllowEmptyCollection()] [string[]] $Lines = @())

    $last = -1
    for ($i = 0; $i -lt $Lines.Count; $i++) {
        if (([string] $Lines[$i]).TrimStart().StartsWith($script:NoteMarker)) { $last = $i }
    }
    if ($last -ge 0 -and $last -lt $Lines.Count - 1) {
        return (@($Lines[($last + 1)..($Lines.Count - 1)]) -join "`n")
    }
    return ($Lines -join "`n")
}

function Get-StopReason {
    <#
        Why the agent stopped, in one word, read from the tail of its own log. The retry
        loop and the tests both call this, so what the tests assert is what actually runs.

            auth       the account's login expired or is missing. Another account or
                       limitFallback can carry on; otherwise a person has to log in
            limit      the subscription allowance ran out. Wait it out and resume the
                       same conversation - nothing is lost, the work is mid-thought
            transient  the link dropped. Back off briefly and resume
            context    the conversation outgrew its window. A resume would replay the
                       transcript that overflowed, so the same target is picked up in a
                       fresh conversation instead
            stop       everything else, including the agent stopping to ask a question -
                       which from the outside looks exactly like a failure, and must
                       reach a person rather than be retried into silence

        The order is not arbitrary. Context is decided first because "the context limit"
        contains the word limit: read as a spent allowance it would sleep for half an
        hour and then resume straight back into the same overflow.
    #>
    param([Parameter(Mandatory)] [AllowEmptyString()] [string] $LogTail)

    $runtime = Get-LimitSignal -LogTail $LogTail -RuntimeOnly
    if ($runtime -match $script:ContextPattern) { return 'context' }
    # A login that expired is not a spent allowance: waiting for a reset changes nothing,
    # and another account (or another CLI) can carry on. Decided on the runtime's word only.
    if ($runtime -match $script:AuthPattern) { return 'auth' }

    $signal = Get-LimitSignal -LogTail $LogTail
    if ($signal -match $script:LimitPattern) { return 'limit' }
    if ($signal -match $script:TransientPattern) { return 'transient' }
    return 'stop'
}

function Get-AgentLastWords {
    <#
        What the agent said when it ended its turn, read from its log: the `result` of
        the last result record, or failing that the prose of its last assistant message.

        This is what a stop note was missing. The verification can only say what the
        repository shows - "the branch has no commits on it" - and the reason, nearly
        always a question the agent is waiting on, sat in a JSONL log that nobody reads
        at seven in the morning. Only the agent's own prose counts here: a tool result
        is whatever it happened to read, not something it said.

        Long messages keep their end, which is where the question is. The LESSONS block an
        agent ends with is phasekit's to collect, not something a person needs in a stop
        note, and it would push the question out of the kept end: it is dropped unless
        -KeepLessons asks for it.
    #>
    param(
        [Parameter(Mandatory)] [AllowEmptyString()] [string] $LogTail,
        [int] $MaxChars = 4000,
        [switch] $KeepLessons
    )

    $result = ''
    $prose = ''
    foreach ($line in ($LogTail -split "`n")) {
        $trimmed = $line.Trim()
        if (-not $trimmed.StartsWith('{')) { continue }
        try { $d = $trimmed | ConvertFrom-Json } catch { continue }
        # Antigravity: the result's response, or failing that the last prose step.
        if ($d.PSObject.Properties['event'] -and -not $d.PSObject.Properties['type']) {
            if ($d.event -eq 'result' -and $d.result) {
                $result = if ($d.result.response) { [string] $d.result.response } elseif ($d.result.error) { [string] $d.result.error } else { '' }
            }
            elseif ($d.event -eq 'step_update' -and $d.step_update.step_type -eq 'agent_response' -and $d.step_update.text_delta) {
                $prose = [string] $d.step_update.text_delta
            }
            continue
        }
        if ($d.type -eq 'result' -and $d.result) { $result = [string] $d.result }
        elseif ($d.type -eq 'assistant') {
            $texts = @($d.message.content | Where-Object { $_.type -eq 'text' -and $_.text } | ForEach-Object { [string] $_.text })
            if ($texts.Count) { $prose = $texts -join "`n" }
        }
    }

    $words = if ($result) { $result } else { $prose }
    if (-not $KeepLessons) { $words = Remove-LessonsBlock -Text $words }
    $words = $words.Trim()
    if ($words.Length -gt $MaxChars) { $words = '[...] ' + $words.Substring($words.Length - $MaxChars) }
    return $words
}

function Get-ResetWaitMinutes {
    <#
        The limit message usually says when the allowance comes back:

            You've hit your session limit ⎿ resets 10:50pm (Europe/Rome)

        Waiting a fixed interval instead wastes retries — six twenty-minute waits is two
        hours, and a reset three hours out then exhausts every attempt without ever
        reaching it. So: sleep until the announced time when there is one, and fall back
        to the fixed interval when there is not.

        Antigravity says how long instead, measured on agy 1.5.12 (2026-11-19):

            Individual quota reached. ... Resets in 4h34m50s.

        That is read too (days, hours, minutes and seconds, as many as it gives), with the
        same margin. Waiting a fixed 20 minutes against it spent two retries for nothing.

        Returns $null when no reset time can be read.
    #>
    param([Parameter(Mandatory)] [string] $LogTail)

    # 12-hour with am/pm, or 24-hour. Take the LAST match: the tail may contain older
    # limit messages from earlier in the same run.
    # A bare number after "resets" is not enough — "resets 23 minutes from now" would be
    # read as 23:00 — so require either explicit minutes or a meridiem.
    $m = [regex]::Matches($LogTail, '(?i)resets\s+(?:at\s+)?(\d{1,2})(?::(\d{2}))?\s*(am|pm)?')
    $g = $null
    for ($i = $m.Count - 1; $i -ge 0; $i--) {
        if ($m[$i].Groups[2].Success -or $m[$i].Groups[3].Success) { $g = $m[$i]; break }
    }

    # "Resets in 4h34m50s": a duration, with no time zone to get wrong. The later of the two
    # forms in the tail is the newer message.
    $d = [regex]::Matches($LogTail, '(?i)resets\s+in\s+((?:\d+[dhms])+)(?![a-z])')
    if ($d.Count -gt 0 -and (-not $g -or $d[$d.Count - 1].Index -gt $g.Index)) {
        $seconds = 0.0
        foreach ($part in [regex]::Matches($d[$d.Count - 1].Groups[1].Value, '(\d+)([dhms])', 'IgnoreCase')) {
            $n = [double] $part.Groups[1].Value
            $seconds += $n * @{ d = 86400; h = 3600; m = 60; s = 1 }[$part.Groups[2].Value.ToLowerInvariant()]
        }
        if ($seconds -le 0) { return $null }
        return [int] ([math]::Ceiling($seconds / 60) + 2)
    }

    if (-not $g) { return $null }
    $g = $g.Groups

    $hour = [int] $g[1].Value
    $min = if ($g[2].Success) { [int] $g[2].Value } else { 0 }
    $mer = $g[3].Value.ToLowerInvariant()

    if ($mer -eq 'pm' -and $hour -lt 12) { $hour += 12 }
    if ($mer -eq 'am' -and $hour -eq 12) { $hour = 0 }
    if ($hour -gt 23 -or $min -gt 59) { return $null }

    $now = Get-Date
    $target = $now.Date.AddHours($hour).AddMinutes($min)
    # A reset time already past means it is tomorrow's.
    if ($target -le $now) { $target = $target.AddDays(1) }

    # A couple of minutes of margin: resuming at the exact reset second tends to fail again.
    $wait = [math]::Ceiling(($target - $now).TotalMinutes) + 2

    # The message reports the reset in its own timezone, which may not be this machine's.
    # A wildly implausible answer means the parse was wrong, so refuse it rather than
    # sleeping for half a day.
    if ($wait -le 0 -or $wait -gt 720) { return $null }
    return [int] $wait
}

# The prompt used to pick up an interrupted conversation. It deliberately asks the agent
# to re-establish reality from the gates and the git log rather than trusting its own
# memory of what it had finished.
$script:ContinuePrompt = @'
Continue where you stopped. First re-read the progress ledger and run the gates to
establish what actually landed before the interruption — check `git log` and `git status`,
because a task can be half-done with edits on disk and no commit. Then finish the target
you were interrupted on, under the same rules, and nothing beyond it. Do not redo work
that is already committed.

Stop as soon as that target is committed and its ledger box is ticked. Do not start the
next target, and do not create a branch for it: the runner merges this branch into the
main branch before the next target begins, and a branch stacked on one that has not been
merged yet leaves the runner verifying a branch it is no longer on, which stops the
sequence and needs a person.
'@

function Reset-StreamClock {
    <#
        Forget the timestamp carried over from the log just finished. The follower rolls
        from one phase log to the next, and the first events of the new one would
        otherwise be dated by the end of the old one.
    #>
    $script:LastStreamTime = $null
}

# The detailed view (`phasekit logs -Follow -Full`): whole commands, the edits, and the head
# of every tool's output. Off everywhere else.
$script:StreamFull = $false

function Format-StreamBlock {
    # A block of text, indented under its event, at most $MaxLines lines and $MaxChars
    # characters, saying how much was left out.
    param([AllowEmptyString()] [string] $Text, [string] $Prefix = '      ', [int] $MaxLines = 12, [int] $MaxChars = 2000)
    if (-not $Text) { return @() }
    $t = $Text.TrimEnd()
    $cut = $false
    if ($t.Length -gt $MaxChars) { $t = $t.Substring(0, $MaxChars); $cut = $true }
    $lines = @($t -split "`r?`n")
    $more = 0
    if ($lines.Count -gt $MaxLines) { $more = $lines.Count - $MaxLines; $lines = $lines[0..($MaxLines - 1)] }
    $out = @($lines | ForEach-Object { $Prefix + $_ })
    if ($more -gt 0) { $out += "$Prefix... $more more line(s)" }
    elseif ($cut) { $out += "$Prefix... (cut)" }
    return $out
}

function Write-StreamToolUse {
    param([Parameter(Mandatory)] [string] $Time, [Parameter(Mandatory)] $Tool)
    $i = $Tool.input
    $head = "$Time  -> $($Tool.name)"
    $body = @()
    switch ($Tool.name) {
        { $_ -in @('Bash', 'PowerShell') } {
            if ($i.description) { $head += "  ($($i.description))" }
            $body = Format-StreamBlock -Text ([string] $i.command) -MaxLines 20
        }
        'Read' {
            $head += " $($i.file_path)"
            if ($i.offset -or $i.limit) { $head += "  (from line $($i.offset), $($i.limit) lines)" }
        }
        'Edit' {
            $head += " $($i.file_path)"
            $body = @(Format-StreamBlock -Text ([string] $i.old_string) -Prefix '      - ' -MaxLines 8) +
                    @(Format-StreamBlock -Text ([string] $i.new_string) -Prefix '      + ' -MaxLines 8)
        }
        'Write' {
            $head += " $($i.file_path)"
            $body = Format-StreamBlock -Text ([string] $i.content) -Prefix '      + ' -MaxLines 8
        }
        { $_ -in @('Grep', 'Glob') } {
            $head += " $($i.pattern)"
            if ($i.path) { $head += "  in $($i.path)" }
            if ($i.glob) { $head += "  ($($i.glob))" }
        }
        'TodoWrite' {
            $body = @($i.todos | ForEach-Object {
                    $mark = switch ($_.status) { 'completed' { '[x]' } 'in_progress' { '[>]' } default { '[ ]' } }
                    "      $mark $($_.content)"
                })
        }
        default {
            $json = ($i | ConvertTo-Json -Depth 4 -Compress)
            if ($json.Length -gt 300) { $json = $json.Substring(0, 300) + '...' }
            $head += " $json"
        }
    }
    Write-Host $head -ForegroundColor DarkCyan
    foreach ($l in $body) { Write-Host $l -ForegroundColor Cyan }
}

function Write-StreamToolResult {
    param([Parameter(Mandatory)] $Result)
    $text = if ($Result.content -is [string]) { $Result.content }
            else { (@($Result.content) | Where-Object { $_.type -eq 'text' } | ForEach-Object { $_.text }) -join "`n" }
    $colour = if ($Result.is_error) { 'Red' } else { 'DarkGray' }
    if (-not $text -or -not $text.Trim()) { Write-Host '      | (no output)' -ForegroundColor $colour; return }
    foreach ($l in (Format-StreamBlock -Text $text -Prefix '      | ' -MaxLines 12)) { Write-Host $l -ForegroundColor $colour }
}

function Write-StreamLine {
    <#
        Renders one stream-json line as a readable line of terminal output. Shared by the
        live run and by `phasekit logs`, because a log full of raw JSON is not a log — it
        is the reason you go and look at git instead.

        When replaying, the event's own timestamp is used, so a log reads as history
        rather than as everything having happened just now.
    #>
    param(
        [Parameter(Mandatory)] [AllowEmptyString()] [string] $Line,
        [string] $SessionFile
    )

    if ($Line -notmatch '^\s*\{') {
        if ($Line.Trim()) { Write-Host $Line }
        return
    }

    try { $ev = $Line | ConvertFrom-Json } catch { return }

    # Antigravity speaks its own shape: {"event": ...}. Claude's events have "type".
    if ($ev.PSObject.Properties['event'] -and -not $ev.PSObject.Properties['type']) {
        Write-AgyStreamEvent -Event $ev -SessionFile $SessionFile
        return
    }

    # Not every event carries a timestamp, and the result event - the one most worth
    # dating, because it is the line saying the phase ended - carries none at all. Falling
    # back to the clock there prints a log from three hours ago as though it had just
    # finished, which is how a run that died at ten reads as one still working at one.
    # Carry the last stamp the stream did supply; the clock is only for what comes before
    # the first one.
    if ($ev.timestamp) {
        try { $script:LastStreamTime = ([datetime] $ev.timestamp).ToLocalTime() } catch { }
    }
    $t = if ($script:LastStreamTime) { $script:LastStreamTime.ToString('HH:mm:ss') }
         else { (Get-PhaseKitNow).ToString('HH:mm:ss') }

    if ($SessionFile -and $ev.session_id -and $ev.session_id -ne $script:SessionId) {
        $script:SessionId = $ev.session_id
        Set-Content -LiteralPath $SessionFile -Value $ev.session_id
    }

    switch ($ev.type) {
        'system' {
            if ($ev.subtype -eq 'init') {
                Write-Host "$t  session $($ev.session_id)  cwd $($ev.cwd)" -ForegroundColor DarkGray
            }
            elseif ($ev.subtype -eq 'compact_boundary') {
                # A conversation that compacts again and again without writing is looping
                # (PLAN.md 1.15): each compaction gets a line, so the log shows it.
                $m = $ev.compact_metadata
                $sizes = if ($m -and $m.pre_tokens -and $m.post_tokens) {
                    " ($(Format-TokenCount ([double] $m.pre_tokens)) -> $(Format-TokenCount ([double] $m.post_tokens)) tokens)"
                } else { '' }
                Write-Host "$t  context compacted$sizes" -ForegroundColor DarkGray
            }
        }
        'assistant' {
            foreach ($c in $ev.message.content) {
                switch ($c.type) {
                    'text' {
                        if ($c.text.Trim()) { Write-Host "$t  $($c.text.Trim())" }
                    }
                    'thinking' {
                        # Headless runs record that the model reasoned, not what it thought:
                        # the text arrives empty. The marker still says it is working.
                        if ($script:StreamFull) { Write-Host "$t  (thinking)" -ForegroundColor DarkGray }
                    }
                    'tool_use' {
                        # break leaves this switch only: the compact line below is skipped.
                        if ($script:StreamFull) { Write-StreamToolUse -Time $t -Tool $c; break }
                        $detail = switch ($c.name) {
                            'Bash' { $c.input.command }
                            'PowerShell' { $c.input.command }
                            'Read' { $c.input.file_path }
                            'Edit' { $c.input.file_path }
                            'Write' { $c.input.file_path }
                            'Grep' { $c.input.pattern }
                            'Glob' { $c.input.pattern }
                            'Task' { $c.input.description }
                            default { '' }
                        }
                        $detail = ([string] $detail) -replace '\s+', ' '
                        if ($detail.Length -gt 100) { $detail = $detail.Substring(0, 100) + '...' }
                        Write-Host "$t  -> $($c.name) $detail" -ForegroundColor DarkCyan
                    }
                }
            }
        }
        'user' {
            # What each tool gave back. Only in the detailed view: the compact one is meant
            # to be read at a glance, and a test run's output is hundreds of lines.
            if ($script:StreamFull) {
                foreach ($c in @($ev.message.content)) {
                    if ($c -and $c.type -eq 'tool_result') { Write-StreamToolResult -Result $c }
                }
            }
        }
        'result' {
            $cost = if ($ev.total_cost_usd) { '  $' + ([math]::Round($ev.total_cost_usd, 2)) } else { '' }
            Write-Host ''
            if ($ev.is_error) {
                # A run that failed printed the same green DONE as one that worked, the only
                # difference being turns=0 - which reads as a phase that had nothing to do,
                # not as one that never started. Resuming a session the machine no longer
                # has ends exactly like that, in under a second, and the log it leaves is
                # then the newest in the directory: the follower rolls onto it and shows a
                # green DONE for a run that never happened.
                Write-Host "$t  FAILED  $($ev.subtype)  turns=$($ev.num_turns)$cost" -ForegroundColor Red
                foreach ($e in @($ev.errors)) {
                    $msg = if ($e -is [string]) { $e } else { $e.message }
                    if ($msg) { Write-Host "          $msg" -ForegroundColor Red }
                }
            } else {
                Write-Host "$t  DONE  turns=$($ev.num_turns)$cost" -ForegroundColor Green
            }
            Write-TargetSoFar
            if ($ev.result) { Write-Host $ev.result }
        }
    }
}

# The log the stream being rendered comes from; set by whoever renders it.
$script:StreamLogPath = $null

function Write-TargetSoFar {
    <#
        After each turn of the agent, one line with what its target has used so far, every
        attempt and review included. It is what the "$" on the DONE line cannot say alone:
        that figure is one process, and a target is usually several.
    #>
    $path = $script:StreamLogPath
    if (-not $path -or -not (Test-Path -LiteralPath $path)) { return }
    $leaf = Split-Path -Leaf $path
    if ($leaf -notmatch '^(phase|review)-(?<target>.+)-\d{8}-\d{6}\.log$') { return }
    try {
        $s = Get-TargetSpend -LogDir (Split-Path -Parent $path) -Target $Matches['target']
        if ($s.requests -le 0) { return }
        $ctx = if ($s.context -gt 0) { "; context now $(Format-TokenCount $s.context)" } else { '' }
        Write-Host ("          {0} so far: {1}{2}" -f $Matches['target'], (Format-SpendLine $s), $ctx) -ForegroundColor DarkGray
    } catch { }
}

function Add-LogLine {
    <#
        Appends one line of the agent's output to its log, and never lets the log stop the
        run. Anything that reads the log - a forecast, a report, an editor, a virus scanner -
        can hold it without write sharing for a moment, and a plain Add-Content then throws
        "being used by another process". That throw travelled out of the pipeline and the
        runner read it as a failed start, stopping the sequence while the agent kept working
        with nobody listening. Wait it out instead; only after several seconds give up on
        this one line and say so in the next one that does land.

        Not through Add-Content, which has a bug of its own here (PowerShell issue 27947,
        measured on 7.6.10): it opens the file for reading and writing, and when that open
        meets a holder it retries for writing alone but still builds a reader on it, and
        throws "Stream was not readable" - an ArgumentException, not an IOException. A
        holder that shares only writing does it every time; one that lets go between the two
        opens, now and then. That throw stopped the runner three times (2.6, 3.11, 1.15).
        Written here directly, the same bytes - UTF-8 without a BOM, a CRLF on Windows -
        open for writing only and sharing everything, so a reader never stands in the way.
    #>
    param(
        [Parameter(Mandatory)] [string] $LogPath,
        [Parameter(Mandatory)] [AllowEmptyString()] [string] $Line
    )
    if ($script:LogLinesLost -gt 0) {
        $Line = '{"type":"phasekit","subtype":"log_lines_lost","count":' + $script:LogLinesLost + '}' + "`n" + $Line
    }
    $bytes = [System.Text.UTF8Encoding]::new($false).GetBytes($Line + [Environment]::NewLine)
    # Relative to PowerShell's location, as Add-Content read it: .NET's own directory is another.
    $path = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($LogPath)
    for ($try = 0; $try -lt 50; $try++) {
        try {
            $stream = [System.IO.FileStream]::new($path, [System.IO.FileMode]::Append, [System.IO.FileAccess]::Write,
                                                  [System.IO.FileShare]::ReadWrite -bor [System.IO.FileShare]::Delete)
            try { $stream.Write($bytes, 0, $bytes.Length) } finally { $stream.Dispose() }
            $script:LogLinesLost = 0
            return
        }
        catch [System.IO.IOException] { Start-Sleep -Milliseconds 200 }
    }
    $script:LogLinesLost = 1 + [int] $script:LogLinesLost
    Write-Host "  log busy for 10 s - one line of output not written to $LogPath" -ForegroundColor Yellow
}

# ---------------------------------------------------------------------------
# Agent backends: Claude Code and Google Antigravity
# ---------------------------------------------------------------------------
#
# A model written "agy:<slug>" runs on the Antigravity CLI (agy) with that model, under the
# Antigravity account's own plan quota; any other model runs on Claude Code. Every caller
# keeps building claude's arguments, and ConvertTo-AgentCommand decides which CLI runs them
# and translates for agy, so one place knows the difference. Measured against agy 1.5.9:
# `-p`, `--model <slug>`, `--output-format stream-json`, `--conversation <id>` to resume,
# `--dangerously-skip-permissions`, `--settings <json>` for this session only; events are
# {"event":"init"|"step_update"|"result", ...} carrying a conversation_id.

# Antigravity's own words for a spent quota. Kept apart from LimitPattern and matched only
# against what agy itself reports (its result error and stderr), never the agent's prose.
$script:AgyLimitPattern = 'quota|RESOURCE_EXHAUSTED|rate.?limit|usage limit|\b429\b|exhausted'

# The commands an Antigravity read-only run (the reviewer, the arbiter) may run: the git
# commands that only read, alone or chained with ; or &&, and nothing else. Measured on agy
# 1.5.11: agy matches a command() rule against the whole command line, so the old
# `git (diff|log|...)( .*)?` refused `git status; git log -1` and let
# `git log -1; Get-Date` run. Anchored at both ends, and with no character in the arguments
# that could start another command, a pipe, a redirection or a substitution. The
# characters are literal in a single-quoted string; agy and .NET read the same regex.
$script:_AgyBad = ';&|<>$()`{}\r\n'
$script:_AgyDq = '"'
$script:_AgySq = "'"
$script:_AgyTail = (
    '([^ \t' + $script:_AgyBad + $script:_AgyDq + $script:_AgySq + ']' +
    '|' + $script:_AgyDq + '[^' + $script:_AgyBad + $script:_AgyDq + ']*' + $script:_AgyDq +
    '|' + $script:_AgySq + '[^' + $script:_AgyBad + $script:_AgySq + ']*' + $script:_AgySq + ')*'
)
$script:_AgyAfterOutput = '[^= \t' + $script:_AgyBad + $script:_AgyDq + $script:_AgySq + '\\]'
function script:_AgyNot([string] $ch) {
    return '[^' + $ch + ' \t' + $script:_AgyBad + $script:_AgyDq + $script:_AgySq + '\\]'
}
$script:_AgyDdBody = (
    '(' + (_AgyNot 'o') +
    '|o(' + (_AgyNot 'u') +
    '|u(' + (_AgyNot 't') +
    '|t(' + (_AgyNot 'p') +
    '|p(' + (_AgyNot 'u') +
    '|u(' + (_AgyNot 't') +
    '|t' + $script:_AgyAfterOutput + '))))))'
)
$script:_AgyDqTok = (
    $script:_AgyDq + '([^-'+ $script:_AgyBad + $script:_AgyDq + '][^' + $script:_AgyBad + $script:_AgyDq + ']*' +
    '|-[^-' + $script:_AgyBad + $script:_AgyDq + '\\][^' + $script:_AgyBad + $script:_AgyDq + ']*)?' + $script:_AgyDq
)
$script:_AgySqTok = (
    $script:_AgySq + '([^-'+ $script:_AgyBad + $script:_AgySq + '][^' + $script:_AgyBad + $script:_AgySq + ']*' +
    '|-[^-' + $script:_AgyBad + $script:_AgySq + '\\][^' + $script:_AgyBad + $script:_AgySq + ']*)?' + $script:_AgySq
)
$script:_AgyToken = (
    '(([^- \t' + $script:_AgyBad + $script:_AgyDq + $script:_AgySq + '\\]' +
    '|-[^- \t' + $script:_AgyBad + $script:_AgyDq + $script:_AgySq + '\\]' +
    '|--' + $script:_AgyDdBody + ')' + $script:_AgyTail +
    '|-|--(o|ou|out|outp|outpu)?|' + $script:_AgyDqTok + '|' + $script:_AgySqTok + ')'
)
$script:AgyReadOnlySegment = 'git (diff|log|show|status|blame|ls-files|rev-parse|merge-base|cat-file)( +' + $script:_AgyToken + ')*'
$script:AgyReadOnlyRegex = '^' + $script:AgyReadOnlySegment + '( *(;|&&) *' + $script:AgyReadOnlySegment + ')* *$'

function Get-AgyReadOnlyNote {
    <#
        The rule above in words, for the prompt of every Antigravity read-only run. A run
        that tries any other command is refused and ends at once with no answer (measured);
        told the rule, a run read files with its own tools and nothing was refused.
    #>
    return ("The only commands you may run are git diff, log, show, status, blame, ls-files, rev-parse, " +
            "merge-base and cat-file, alone or chained with ; or && - no pipe, no redirection, no `$(...), " +
            "no other command. Read and search files with your file-viewing and search tools, never with " +
            "Select-String, Get-Content, grep or cat. Any other command is refused, and a refused command " +
            "ends your run before you can answer.")
}

function Get-AgyDenial {
    <#
        Whether an Antigravity run ended refused: its last result carries a denied_actions
        entry. Measured on agy 1.5.11: the result then says SUCCESS with an empty response,
        so neither the exit code nor the status tells. Also the command line that was
        refused, from the last tool step that failed, for the note and the resume message.
    #>
    param([Parameter(Mandatory)] [AllowEmptyString()] [string] $LogTail)
    $out = [pscustomobject]@{ denied = $false; command = '' }
    $command = ''
    foreach ($line in ($LogTail -split "`n")) {
        $trimmed = $line.Trim()
        if (-not $trimmed.StartsWith('{')) { continue }
        try { $d = $trimmed | ConvertFrom-Json } catch { continue }
        if (-not $d.PSObject.Properties['event']) { continue }
        if ($d.event -eq 'step_update' -and $d.step_update.state -eq 'ERROR' -and $d.step_update.tool_info) {
            $p = $d.step_update.tool_info.parameters
            if ($p -and $p.PSObject.Properties['CommandLine']) { $command = [string] $p.CommandLine }
        }
        elseif ($d.event -eq 'result' -and $d.result) {
            $out.denied = [bool] ($d.result.PSObject.Properties['denied_actions'] -and @($d.result.denied_actions).Count)
            $out.command = if ($out.denied) { $command } else { '' }
            $command = ''
        }
    }
    return $out
}

function Get-AgentBackend {
    param([string] $Model)
    if ($Model -match '^(?i)agy:') { return 'agy' }
    return 'claude'
}

function Get-AgyExecutable {
    <#
        Where agy is. PATH first; then the installer's default places, because a runner
        started by a scheduler or a terminal opened before the install has an older PATH.
    #>
    $c = Get-Command agy -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($c) { return $c.Source }
    $candidates = @()
    if ($env:LOCALAPPDATA) { $candidates += (Join-Path $env:LOCALAPPDATA 'agy' 'bin' 'agy.exe') }
    if ($HOME) { $candidates += (Join-Path $HOME '.local' 'bin' 'agy'); $candidates += (Join-Path $HOME '.agy' 'bin' 'agy') }
    foreach ($p in $candidates) { if (Test-Path -LiteralPath $p) { return $p } }
    return $null
}

function ConvertTo-AgentCommand {
    <#
        Which CLI runs these claude-style arguments, and the arguments it gets.

        Antigravity is chosen when the model is "agy:<slug>", or when the conversation being
        resumed is an Antigravity one (its pinned id is "agy:<id>"). Its arguments are
        translated: --resume becomes --conversation, claude-only flags are dropped (effort
        is part of an agy model's slug), and two are added. --dangerously-skip-permissions,
        because a headless run has nobody to approve a tool - except for a read-only run
        (the reviewer or the arbiter, recognised by its --allowedTools), which runs in plan
        mode instead, where nothing in the project can be changed, and is allowed only the
        read-only git commands (AgyReadOnlyRegex). And --settings with
        useG1Credits, so a spent plan quota never quietly turns into spending paid AI
        credits unless the person allowed it ("agyCredits": true).
    #>
    param([Parameter(Mandatory)] [AllowEmptyCollection()] [string[]] $ClaudeArgs, [bool] $AllowCredits = $false)

    $a = @($ClaudeArgs)
    $model = ''
    $i = [array]::IndexOf($a, '--model')
    if ($i -ge 0 -and $i + 1 -lt $a.Count) { $model = [string] $a[$i + 1] }
    $r = [array]::IndexOf($a, '--resume')
    $resumeId = if ($r -ge 0 -and $r + 1 -lt $a.Count) { [string] $a[$r + 1] } else { '' }
    $backend = if ($resumeId -match '^(?i)agy:') { 'agy' } else { Get-AgentBackend $model }
    if ($backend -eq 'claude') { return [pscustomobject]@{ exe = 'claude'; args = $a; backend = 'claude' } }

    $exe = Get-AgyExecutable
    if (-not $exe) { throw 'The Antigravity CLI (agy) is not installed or not on PATH: see https://antigravity.google/docs/getting-started?tab=cli' }

    $readOnly = $a -contains '--allowedTools'
    $withValue = @('--permission-mode', '--effort', '--output-format', '--autocompact', '--settings')
    $alone = @('--verbose', '--strict-mcp-config')
    $lists = @('--allowedTools', '--disallowedTools')
    $out = [System.Collections.Generic.List[string]]::new()
    for ($k = 0; $k -lt $a.Count; $k++) {
        $x = [string] $a[$k]
        if ($x -eq '-p' -and $k + 1 -lt $a.Count) { $out.Add('-p'); $out.Add([string] $a[$k + 1]); $k++; continue }
        if ($x -eq '--resume' -and $k + 1 -lt $a.Count) { $out.Add('--conversation'); $out.Add((([string] $a[$k + 1]) -replace '^(?i)agy:', '')); $k++; continue }
        if ($x -eq '-c') { $out.Add('--continue'); continue }
        if ($x -eq '--model' -and $k + 1 -lt $a.Count) {
            $m = [string] $a[$k + 1]
            # A Claude alias ("opus") means nothing to agy: a resumed Antigravity
            # conversation then keeps its own model.
            if ($m -match '^(?i)agy:') { $out.Add('--model'); $out.Add(($m -replace '^(?i)agy:', '')) }
            $k++; continue
        }
        if ($x -in $withValue) { $k++; continue }
        if ($x -in $alone) { continue }
        if ($x -in $lists) {
            while ($k + 1 -lt $a.Count -and -not ([string] $a[$k + 1]).StartsWith('-')) { $k++ }
            continue
        }
        $out.Add($x)
    }
    $out.Add('--output-format'); $out.Add('stream-json')
    # Measured on agy 1.5.9: with no approvals at all, a headless run is refused shell
    # commands but still writes files. Plan mode writes nothing in the project. So the
    # read-only reviewer runs in plan mode, and phasekit still checks the tree afterwards.
    if ($readOnly) { $out.Add('--mode'); $out.Add('plan') }
    else { $out.Add('--dangerously-skip-permissions') }
    $settings = [ordered]@{ useG1Credits = [bool] $AllowCredits }
    # A plan-mode run that tries a command is refused, and then ends with no answer at all
    # (measured). The git commands that only read are allowed, and nothing else: see
    # AgyReadOnlyRegex, and https://antigravity.google/docs/permissions?tab=cli for the syntax.
    if ($readOnly) { $settings.permissions = @{ allow = @("command(regex:$script:AgyReadOnlyRegex)") } }
    $out.Add('--settings'); $out.Add(($settings | ConvertTo-Json -Compress -Depth 4))
    return [pscustomobject]@{ exe = $exe; args = @($out); backend = 'agy' }
}

function Get-AgyConversationId {
    param($Event)
    foreach ($p in @($Event.init, $Event.step_update, $Event.result, $Event)) {
        if ($p -and $p.PSObject.Properties['conversation_id'] -and $p.conversation_id) { return [string] $p.conversation_id }
    }
    return ''
}

function Write-AgyStreamEvent {
    <#
        One Antigravity stream event as a readable line, in the same shape as Claude's: the
        session, the agent's prose, one line per tool (with its parameters and output in the
        detailed view), and the ending. agy's events carry no timestamp, so the clock is
        used, and a replayed log shows when it was read rather than when it happened.
    #>
    param([Parameter(Mandatory)] $Event, [string] $SessionFile)

    $t = (Get-PhaseKitNow).ToString('HH:mm:ss')
    $cid = Get-AgyConversationId -Event $Event
    if ($SessionFile -and $cid -and "agy:$cid" -ne $script:SessionId) {
        $script:SessionId = "agy:$cid"
        Set-Content -LiteralPath $SessionFile -Value "agy:$cid"
    }

    switch ($Event.event) {
        'init' {
            $m = if ($Event.init.model) { "  model $($Event.init.model)" } else { '' }
            Write-Host "$t  session agy:$cid$m  cwd $($Event.init.cwd)" -ForegroundColor DarkGray
        }
        'step_update' {
            $s = $Event.step_update
            if ($s.state -ne 'DONE') { break }
            switch ($s.step_type) {
                'agent_response' { if ($s.text_delta -and $s.text_delta.Trim()) { Write-Host "$t  $($s.text_delta.Trim())" } }
                'tool' {
                    $params = $s.tool_info.parameters
                    $values = @()
                    if ($params) { $values = @($params.PSObject.Properties | ForEach-Object { [string] $_.Value } | Where-Object { $_ }) }
                    if ($script:StreamFull) {
                        Write-Host "$t  -> $($s.tool_name)" -ForegroundColor DarkCyan
                        foreach ($v in $values) { foreach ($l in (Format-StreamBlock -Text $v -MaxLines 20)) { Write-Host $l -ForegroundColor Cyan } }
                        if ($s.tool_info.output) { foreach ($l in (Format-StreamBlock -Text ([string] $s.tool_info.output) -Prefix '      | ' -MaxLines 12)) { Write-Host $l -ForegroundColor DarkGray } }
                    }
                    else {
                        $detail = (($values | Select-Object -First 1) -join '') -replace '\s+', ' '
                        if ($detail.Length -gt 100) { $detail = $detail.Substring(0, 100) + '...' }
                        Write-Host "$t  -> $($s.tool_name) $detail" -ForegroundColor DarkCyan
                    }
                }
            }
        }
        'result' {
            $res = $Event.result
            Write-Host ''
            if ($res.status -eq 'SUCCESS') { Write-Host "$t  DONE  turns=$($res.num_turns)" -ForegroundColor Green }
            else {
                Write-Host "$t  FAILED  $($res.status)" -ForegroundColor Red
                if ($res.error) { Write-Host "          $($res.error)" -ForegroundColor Red }
            }
            Write-TargetSoFar
            if ($res.response) { Write-Host $res.response }
        }
    }
}

function Format-ModelLabel {
    # "opus/high", or just the identifier for an Antigravity model, whose effort is part of
    # its name: printing "/ effort high" beside it would claim a setting that does not apply.
    param([string] $Model, [string] $Effort, [string] $Separator = '/')
    if (-not $Effort -or (Get-AgentBackend $Model) -eq 'agy') { return $Model }
    return "$Model$Separator$Effort"
}

# ---------------------------------------------------------------------------
# Choosing the model for each target
# ---------------------------------------------------------------------------
#
# Three tiers - mechanical, standard, hard - each mapped to a model and an effort the person
# chooses in "tiers". A target gets a tier from its autoSequence entry, or, with
# "autoTier": true, from what its plan section says. An explicit "model" on an entry always
# wins. This is the routing half of a cascade; fixRounds is the escalation half, and the
# literature on model routing finds the two together beat either alone (Moslem & Kelleher,
# arXiv 2603.04445). The classifier is deliberately plain - keywords and length - so that
# `phasekit models` can say why each target got what it got.

$script:TierNames = @('mechanical', 'standard', 'hard')
$script:TierSignals = @{
    hard       = 'algorithm|concurren\w*|race condition|\brace\b|deadlock|security|crypto\w*|authenticat\w*|migrat\w*|performance|perf budget|precision|parser|scheduler|state machine|reconcil\w*|invariant|data loss|architecture|consisten\w*|transaction'
    mechanical = '\bdocs?\b|documentation|readme|changelog|screenshot\w*|store listing|rename|typo|translation|copy edit|bump|version number|licen[cs]e|\bicon\b|formatting|release notes|comment\w*'
}

function Get-TaskTier {
    <#
        mechanical, standard or hard, from the target's own plan section, with the reason.
        Hard: two or more signs of a hard problem (races, security, migrations, invariants...)
        or a section over 900 words. Mechanical: signs of mechanical work (docs, renames,
        screenshots...), none of a hard one, and under 500 words. Everything else: standard.
    #>
    param([Parameter(Mandatory)] $Config, [Parameter(Mandatory)] [string] $Target)
    $text = ''
    try { $text = Get-PlanSectionText -Config $Config -Phase $Target } catch { }
    if (-not $text) { return [pscustomobject]@{ tier = 'standard'; why = 'no plan section to read' } }
    $words = @($text -split '\s+' | Where-Object { $_ }).Count
    $hard = @([regex]::Matches($text, $script:TierSignals.hard, 'IgnoreCase') | ForEach-Object { $_.Value.ToLowerInvariant() } | Select-Object -Unique)
    $mech = @([regex]::Matches($text, $script:TierSignals.mechanical, 'IgnoreCase') | ForEach-Object { $_.Value.ToLowerInvariant() } | Select-Object -Unique)
    if ($hard.Count -ge 2 -or $words -gt 900) {
        $why = @(); if ($hard.Count) { $why += 'mentions ' + (($hard | Select-Object -First 4) -join ', ') }; if ($words -gt 900) { $why += "$words words" }
        return [pscustomobject]@{ tier = 'hard'; why = ($why -join '; ') }
    }
    if ($mech.Count -ge 1 -and $hard.Count -eq 0 -and $words -lt 500) {
        return [pscustomobject]@{ tier = 'mechanical'; why = 'mentions ' + (($mech | Select-Object -First 4) -join ', ') + "; $words words" }
    }
    return [pscustomobject]@{ tier = 'standard'; why = "$words words, no strong sign either way" }
}

function ConvertFrom-ModelSpec {
    # "opus/xhigh" -> opus, xhigh; "sonnet" -> sonnet, no effort; "agy:<id>" -> as is.
    param([string] $Spec)
    $s = ([string] $Spec).Trim()
    if ((Get-AgentBackend $s) -eq 'agy') { return [pscustomobject]@{ model = $s; effort = $null } }
    $m, $e = $s -split '/', 2
    return [pscustomobject]@{ model = $m; effort = $(if ($e) { $e } else { $null }) }
}

function Get-TierSpec {
    <#
        The model and effort a tier runs on: the person's "tiers" when set, otherwise
        mechanical = sonnet/medium, standard = the configured model and effort, hard = the
        configured model at xhigh.
    #>
    param([Parameter(Mandatory)] $Config, [Parameter(Mandatory)] [string] $Tier)
    $t = $Config.tiers
    if ($t) {
        $v = if ($t -is [System.Collections.IDictionary]) { $t[$Tier] } elseif ($t.PSObject.Properties[$Tier]) { $t.$Tier } else { $null }
        if ($v) { return (ConvertFrom-ModelSpec $v) }
    }
    switch ($Tier) {
        'mechanical' { return [pscustomobject]@{ model = 'sonnet'; effort = 'medium' } }
        'hard' {
            $e = if ((Get-AgentBackend $Config.model) -eq 'agy') { $null } else { 'xhigh' }
            return [pscustomobject]@{ model = $Config.model; effort = $e }
        }
        default { return [pscustomobject]@{ model = $Config.model; effort = $Config.effort } }
    }
}

function Resolve-TargetModel {
    <#
        The model and effort a target runs on, and why: the entry's own "model" first; then
        its "tier", or the tier "autoTier" reads from the plan; then the defaults (the
        command line's -Model and -Effort, else phasekit.json's). An entry's "effort" still
        applies on top of a model it names.
    #>
    param([Parameter(Mandatory)] $Config, $Item, [string] $CliModel, [string] $CliEffort)
    $itemEffort = if ($Item -and $Item.effort) { [string] $Item.effort } else { $null }
    if ($Item -and $Item.model) {
        $e = if ($itemEffort) { $itemEffort } else { $CliEffort }
        return [pscustomobject]@{ model = [string] $Item.model; effort = $e; tier = $null; source = 'set on the entry' }
    }
    $tier = if ($Item -and $Item.PSObject.Properties['tier'] -and $Item.tier) { [string] $Item.tier } else { $null }
    $why = 'tier set on the entry'
    if (-not $tier -and $Config.autoTier -and $Item) {
        $auto = Get-TaskTier -Config $Config -Target $Item.target
        $tier = $auto.tier; $why = "auto: $($auto.why)"
    }
    if ($tier) {
        $spec = Get-TierSpec -Config $Config -Tier $tier
        $e = if ($itemEffort) { $itemEffort } else { $spec.effort }
        return [pscustomobject]@{ model = $spec.model; effort = $e; tier = $tier; source = "$tier ($why)" }
    }
    $m = if ($CliModel) { $CliModel } else { $Config.model }
    $e = if ($itemEffort) { $itemEffort } elseif ($CliEffort) { $CliEffort } else { $Config.effort }
    $source = if ($itemEffort) { 'default model, effort set on the entry' } else { 'default' }
    return [pscustomobject]@{ model = $m; effort = $e; tier = $null; source = $source }
}

# ---------------------------------------------------------------------------
# What each CLI needs to be told
# ---------------------------------------------------------------------------

function Get-BackendNote {
    <#
        Two things a prompt says differently depending on the CLI that will run it.

        The project's standing instructions. Claude Code loads CLAUDE.md; the Antigravity CLI
        loads AGENTS.md and GEMINI.md and not CLAUDE.md (its rules documentation). A project
        written for one would leave the other blind to its own rules, so the prompt names
        whichever of them that CLI will not load by itself.

        A few lines of working discipline, aimed at each family's documented failure modes.
        Gemini agents are reported to add what nobody asked for, to guess API signatures, and
        to stop at a surface fix; Google's guidance is concise, direct instructions. Claude's
        guidance for harnesses that compact the context is to say so, so the model does not
        cut the work short to save it.
    #>
    param([Parameter(Mandatory)] $Config, [string] $Model)
    if (-not $Model) { $Model = $Config.model }
    $backend = Get-AgentBackend $Model
    $dirs = @($Config.workingDir, $Config.codeDir) | Where-Object { $_ } | Select-Object -Unique
    $notLoaded = if ($backend -eq 'agy') { @('CLAUDE.md', 'CLAUDE.local.md') } else { @('AGENTS.md', 'GEMINI.md') }
    $found = @(foreach ($d in $dirs) { foreach ($n in $notLoaded) { $p = Join-Path $d $n; if (Test-Path -LiteralPath $p) { $p } } }) | Select-Object -Unique
    $out = ''
    if ($found.Count) {
        $out += ("PROJECT INSTRUCTIONS: this project keeps standing instructions in " + ($found -join ', ') +
                 ". Your CLI does not load that file by itself. Read it in full before anything else and follow it " +
                 "as your own instructions, together with any file it tells you to read.`n`n")
    }
    if ($backend -eq 'agy') {
        $out += ("WORKING DISCIPLINE: stay strictly inside this task's scope; add no dependency, framework, file or " +
                 "feature it does not ask for. Before you call a function or an API, find its definition in the code " +
                 "or the installed package and match its real signature; never guess one. Fix the cause, not the " +
                 "symptom. Report a check as passed only if you ran it in this session and read its output.`n`n")
    }
    else {
        $out += ("CONTEXT: this conversation is compacted automatically as it grows. Do not cut the work short or skip " +
                 "a check to save context; finish the task.`n`n")
    }
    return $out
}

# The longest prompt phasekit passes on a command line; a longer one goes through a file
# (ConvertTo-PromptFileArgs). Measured 2026-11-18 on Windows 11 with claude 2.1.325 and agy
# 1.5.11, both native .exe files: the longest single argument that still started was 32,717
# characters for C:\Users\...\.local\bin\claude.exe --version <arg> and 32,709 for
# C:\Users\...\agy\bin\agy.exe --version <arg> - a whole command line of 32,766 characters
# both times. One more and the start failed with "The filename or extension is too long"
# (CreateProcessW: 32,767 including the terminating null). Every run also carries its flags
# (an agy read-only run's settings JSON is over 400 characters), and the quotes and
# backslashes in a prompt are escaped and so can count twice: hence a limit far below that.
# Through a .cmd shim, which an npm-installed claude is, cmd.exe allows only 8,191 for the
# whole line, which a prompt just under this limit plus its flags can still exceed.
$script:MaxCommandLinePrompt = 8000

function Get-PromptFilePrompt {
    <#
        What goes on the command line instead of a prompt that is too long for it. The
        "Prompt file:" line is how the fake CLIs find the file (tests/fake-*), so keep it.
    #>
    param([Parameter(Mandatory)] [string] $Path, [int] $Length)
    return ("Your instructions are longer than a command line can carry ($Length characters), so phasekit " +
            "wrote them to a file. Read that file first, all of it (in parts if your file tool limits one " +
            "read), and then follow it exactly, as if its text were this message. It is your whole task.`n" +
            "Prompt file: $Path")
}

function ConvertTo-PromptFileArgs {
    <#
        The same arguments, with a prompt (-p) longer than -MaxChars written to
        <Dir>/prompt-<target>-<stamp>.md and replaced by a short prompt that says to read it.
        Returns args, and file (the prompt file, or $null when the prompt stayed as it was);
        the caller removes the file when its run ends.

        Measured on task 2.1: a 40,000-character diff in an agy reviewer's prompt made a
        command line Windows refuses to start, and the whole review was lost with it. Every
        kind of run goes through here - target, fix round, reviewer, arbiter, hand-over -
        because a task section, the lessons, a handoff or a fix round's findings can be long
        too.
    #>
    param(
        [Parameter(Mandatory)] [AllowEmptyCollection()] [string[]] $ClaudeArgs,
        [Parameter(Mandatory)] [string] $Dir,
        [Parameter(Mandatory)] [string] $Target,
        [int] $MaxChars = $script:MaxCommandLinePrompt
    )
    $a = @($ClaudeArgs)
    $i = [array]::IndexOf($a, '-p')
    if ($i -lt 0 -or $i + 1 -ge $a.Count -or ([string] $a[$i + 1]).Length -le $MaxChars) {
        return [pscustomobject]@{ args = $a; file = $null }
    }
    $prompt = [string] $a[$i + 1]
    New-Item -ItemType Directory -Path $Dir -Force | Out-Null
    $safe = $Target -replace '[^\w.-]', '_'
    $stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
    $file = Join-Path $Dir ("prompt-{0}-{1}.md" -f $safe, $stamp)
    # A reviewer and its resume, or two reviewers, can start within the same second.
    for ($n = 2; Test-Path -LiteralPath $file; $n++) { $file = Join-Path $Dir ("prompt-{0}-{1}-{2}.md" -f $safe, $stamp, $n) }
    [System.IO.File]::WriteAllText($file, $prompt, [System.Text.UTF8Encoding]::new($false))
    $full = (Resolve-Path -LiteralPath $file).ProviderPath
    $copy = [string[]] $a.Clone()
    $copy[$i + 1] = Get-PromptFilePrompt -Path $full -Length $prompt.Length
    return [pscustomobject]@{ args = $copy; file = $full }
}

function Invoke-Agent {
    <#
        Runs claude and renders its stream-json output as one readable line per event.
        Plain text output prints nothing until the very end of a run that can last an
        hour, which is indistinguishable from a hang.
    #>
    param(
        [Parameter(Mandatory)] [string[]] $ClaudeArgs,
        [Parameter(Mandatory)] [string]   $LogPath,
        [Parameter(Mandatory)] [string]   $SessionFile
    )

    Reset-StreamClock
    # Claude Code or Antigravity, decided by the model or by the conversation resumed.
    $cmd = ConvertTo-AgentCommand -ClaudeArgs $ClaudeArgs -AllowCredits ([bool] $script:AgyCredits)
    # Whose allowance a limit belongs to: a Claude account's, or Antigravity's.
    $script:LastAgentBackend = $cmd.backend
    Write-Host ''
    Write-Host ('-' * 72) -ForegroundColor DarkGray
    $shown = if ($cmd.backend -eq 'agy') { 'agy' } else { 'claude' }
    Write-Host "$shown $($cmd.args -join ' ')" -ForegroundColor DarkGray

    # Read at every start, not once per run, so `phasekit account` reaches the very next
    # claude - including the resume that follows a usage-limit wait. Claude accounts only:
    # Antigravity runs under the account its own CLI signed in with.
    $account = Get-ActiveAccount
    $previousConfigDir = $env:CLAUDE_CONFIG_DIR
    if ($cmd.backend -eq 'claude' -and $account.chosen) {
        Write-Host "account $($account.name)  ($($account.dir))" -ForegroundColor DarkGray
        $at = [array]::IndexOf($ClaudeArgs, '--resume')
        if ($at -ge 0 -and $at + 1 -lt $ClaudeArgs.Count) {
            if (-not (Copy-SessionToAccount -SessionId $ClaudeArgs[$at + 1] -ToDir $account.dir)) {
                Write-Host "conversation $($ClaudeArgs[$at + 1]) not found in any account - the resume will fail" -ForegroundColor Yellow
            }
        }
        $env:CLAUDE_CONFIG_DIR = $account.dir
    }
    # A new log opens with the version line. Every retry, resume and restart appends to the
    # same log, so only the first attempt finds it missing or empty. It is a phasekit note,
    # which every reader of the log already skips, so old logs without it read the same.
    if (-not (Test-Path -LiteralPath $LogPath) -or (Get-Item -LiteralPath $LogPath).Length -eq 0) {
        try { Add-LogLine -LogPath $LogPath -Line "$script:NoteMarker $(Get-PhaseKitVersionLine)" } catch { }
    }
    # Which account this attempt runs under, in the log itself: the allowance readings
    # that follow belong to it, and `phasekit dashboard` shows them per account.
    if ($cmd.backend -eq 'claude' -and $account.name -and $account.name -ne '(environment)') {
        try { Add-LogLine -LogPath $LogPath -Line "$script:NoteMarker account $($account.name)" } catch { }
    }
    Write-Host ('-' * 72) -ForegroundColor DarkGray

    # claude writes UTF-8, and PowerShell decodes a native command's output with the
    # console's code page - cp850 or cp1252 on a Windows machine. Every accented letter
    # and dash the agent wrote reached the log as two or three wrong characters, and from
    # there the screen, the stop note and anything else that reads the log. Same fix as
    # the gates, for the same reason.
    $priorEncoding = $null
    try {
        $priorEncoding = [Console]::OutputEncoding
        [Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
    }
    catch { $priorEncoding = $null }

    $script:LastAgentStalled = $false
    $script:StreamLogPath = $LogPath
    # From here an exception is the run failing, not a precondition refusing it: Invoke-Auto
    # reads this to tell "could not start" from "stopped mid-run".
    $script:AgentLaunched = $true
    # The agent is whatever the runner starts from this moment on. PowerShell's call operator
    # does not hand back the PID of the native command it starts, so the guard is given the
    # moment instead, and finds the agent among the runner's children by it.
    $launchedAt = Get-Date
    $launchedBoot = Get-BootSeconds
    $guard = Start-StallGuard -LogPath $LogPath -Minutes $script:StallMinutes -Since $launchedAt -SinceBoot $launchedBoot
    # The loop guard counts only the time an agent runs, never a wait between two attempts.
    $loop = $script:LoopGuard
    if ($loop) { $loop.action = ''; $loop.segmentStart = $launchedAt; $loop.lastCheck = $null }
    try {
        $exe = $cmd.exe
        $runArgs = @($cmd.args)
        $agyLoginGone = $false
        # For tests only (tests/README.md): the line of the agent's that is exactly this text
        # makes the read throw, with the error a holder of the log used to cause (Add-LogLine).
        $fault = [string] $env:PHASEKIT_TEST_STREAM_FAULT
        $render = {
            $line = [string] $_
            if ($fault -and $line -ceq $fault) {
                Write-Error -Exception ([System.ArgumentException]::new('Stream was not readable.')) -ErrorAction Stop
            }
            Add-LogLine -LogPath $LogPath -Line $line
            Write-StreamLine -Line $line -SessionFile $SessionFile
            # What agy itself wrote outside its JSON stream: its words for a lost login.
            if ($cmd.backend -eq 'agy' -and -not $line.TrimStart().StartsWith('{') -and $line -match $script:AgyAuthPattern) { $agyLoginGone = $true }
            # Compacted twice with no change to the tree, or no change for noProgressMinutes:
            # the agent is stopped here, and Invoke-AgentRetries sets it back to work.
            if ($loop -and -not $loop.action) {
                $step = if (Test-CompactionLine -Line $line) { Step-LoopGuardCompaction -Guard $loop } else { '' }
                if (-not $step) { $step = Step-LoopGuardWatch -Guard $loop }
                if ($step) {
                    $loop.action = $step
                    foreach ($id in @(Select-AgentProcess -RunnerPid $PID -Since $launchedAt -SinceBoot $launchedBoot)) { Stop-ProcessTree -Id $id }
                }
            }
        }
        if ($cmd.backend -eq 'agy') {
            # Standard input closed: agy without a login asks for an authorization code on
            # it, and an unattended run has nobody to type one (measured 2026-11-20).
            @() | & $exe @runArgs 2>&1 | ForEach-Object -Process $render
        }
        else { & $exe @runArgs 2>&1 | ForEach-Object -Process $render }
        $code = $LASTEXITCODE
        # A lost login is a failure whatever agy's exit code says, so the retry loop reads why.
        if ($code -eq 0 -and $agyLoginGone) { $code = 1 }
        if (Stop-StallGuard -Guard $guard) {
            $script:LastAgentStalled = $true
            $note = "$script:NoteMarker No output for $($script:StallMinutes) min: the agent was stuck and has been stopped."
            Write-Host ''
            Write-Host $note -ForegroundColor Yellow
            Add-Content -LiteralPath $LogPath -Value ''
            Add-Content -LiteralPath $LogPath -Value $note
            if ($code -eq 0) { $code = 1 }
        }
        if ($loop -and $loop.action -and $code -eq 0) { $code = 1 }
        return $code
    }
    catch {
        # The pipeline stopped part way: an error reading or logging a line. PowerShell does
        # not stop the native command with it (measured 2026-11-23, pwsh 7.6.10): the agent
        # went on working with nobody reading it, an orphan still writing to the branch while
        # the runner stopped or resumed its conversation (2.6, 3.11, 1.15). It is stopped
        # here, the whole error goes into the log, and the error goes on up as it came.
        $err = $_
        foreach ($id in @(Select-AgentProcess -RunnerPid $PID -Since $launchedAt -SinceBoot $launchedBoot)) { Stop-ProcessTree -Id $id }
        Write-RunErrorLog -LogPath $LogPath -ErrorRecord $err
        $script:RunErrorLogged = $err.Exception
        throw
    }
    finally {
        if ($loop -and $loop.segmentStart) {
            # What an agent the guard stopped did after that is not part of the next stretch.
            if (-not $loop.action) { $loop.idleSeconds += ((Get-Date) - $loop.segmentStart).TotalSeconds }
            $loop.segmentStart = $null
        }
        $null = Stop-StallGuard -Guard $guard
        $env:CLAUDE_CONFIG_DIR = $previousConfigDir
        if ($priorEncoding) { try { [Console]::OutputEncoding = $priorEncoding } catch { } }
    }
}

# How long an agent may stay silent. Set from the config by Invoke-AgentWithLimitRetry.
$script:StallMinutes = 45

# Antigravity's own words when its agent has finished but the CLI waits on background
# commands that never end. Measured 2026-11-16: it sat like this for six and a half hours.
$script:AgyIdlePattern = 'root agent idle; waiting for \d+ background task'

function Start-StallGuard {
    <#
        Watches the agent's log from a thread of its own while the agent runs, and stops
        the agent's process tree once the log has not grown for -Minutes. Nothing else
        ends a run that hangs: the CLI is alive, so the watchdog sees a healthy runner, and
        the pipeline reading its output waits forever. A long tool call - a full gates run
        - writes nothing until it returns, which is why the default is generous. When the
        log's last line is Antigravity saying it is idle and waiting on background tasks,
        a fifth of the time is enough: that state does not end by itself.

        What it stops is the agent and nothing else (Select-AgentProcess): the runner's
        children started at or after -Since, the moment Invoke-Agent launched the CLI. Not
        the runner, not the guard (a thread of the runner, not a process), and not the
        runner's console host: a runner started with -Detach is the first process of its
        own hidden console, so on Windows its conhost.exe is a child of the runner too.
        Stopping that one (measured 2026-11-19, during 2.4) left the runner unable to start
        any native command again.

        Returns a handle for Stop-StallGuard, or $null when the guard is off.
    #>
    param(
        [Parameter(Mandatory)] [string] $LogPath,
        [double] $Minutes,
        [datetime] $Since = (Get-Date),
        # The same moment on Linux's boot clock (Get-BootSeconds), as Select-AgentProcess takes it.
        [object] $SinceBoot = (Get-BootSeconds),
        [int] $RunnerPid = $PID
    )
    if (-not ($Minutes -gt 0)) { return $null }

    $state = [hashtable]::Synchronized(@{ stop = $false; stalled = $false; stopped = @() })
    $job = Start-ThreadJob -ArgumentList $RunnerPid, $LogPath, $Minutes, $state, ${function:Stop-ProcessTree}.ToString(), $script:AgyIdlePattern, $Since, ${function:Select-AgentProcess}.ToString(), $SinceBoot -ScriptBlock {
        param($runnerPid, $log, $minutes, $state, $killDef, $idlePattern, $since, $selectDef, $sinceBoot)
        ${function:Stop-ProcessTree} = $killDef
        ${function:Select-AgentProcess} = $selectDef
        $started = Get-Date
        $poll = [Math]::Max(0.5, [Math]::Min(15, $minutes * 60 / 6))
        while (-not $state.stop) {
            Start-Sleep -Milliseconds ([int] ($poll * 1000))
            if ($state.stop) { break }
            $last = $started
            $limit = $minutes
            if (Test-Path -LiteralPath $log) {
                $item = Get-Item -LiteralPath $log
                if ($item.LastWriteTime -gt $last) { $last = $item.LastWriteTime }
                $tail = @(Get-Content -LiteralPath $log -Tail 2 -ErrorAction SilentlyContinue) -join "`n"
                if ($tail -match $idlePattern) { $limit = $minutes / 5 }
            }
            if (((Get-Date) - $last).TotalMinutes -lt $limit) { continue }
            $state.stalled = $true
            # Chosen before the first stop: what stopping starts (taskkill.exe is a child
            # of the runner too) is not the agent.
            $agent = @(Select-AgentProcess -RunnerPid $runnerPid -Since $since -SinceBoot $sinceBoot)
            $state.stopped = $agent
            foreach ($id in $agent) { Stop-ProcessTree -Id $id }
            break
        }
    }
    return [pscustomobject]@{ job = $job; state = $state }
}

function Select-AgentProcess {
    <#
        The PIDs of the agent a stall guard was started for: the runner's direct children
        that started at or after -Since. Never the runner itself, and never a console host
        (conhost.exe, OpenConsole.exe), whenever it started: without its console the runner
        cannot start another native command. Children that were already there - the
        console host, the process keeping the machine awake - are not the agent either.

        -Processes takes rows of Id, ParentId, Name and StartTime directly, for tests.

        On Linux, with -SinceBoot (Get-BootSeconds at the same moment), the start of each child
        is read from /proc/<pid>/stat and compared on the boot clock. .NET's StartTime there
        is cut to the clock tick, which puts an agent started a few milliseconds after -Since
        before it, and counts from a boot time it works out once, so a wall clock stepped
        since (a fresh CI machine, WSL) moves every start against Get-Date - by more than the
        300 ms that made a child from before the launch look like the agent (2026-11-26).
    #>
    param(
        [Parameter(Mandatory)] [int] $RunnerPid,
        [Parameter(Mandatory)] [datetime] $Since,
        [object] $SinceBoot,
        [object[]] $Processes
    )
    if (-not $PSBoundParameters.ContainsKey('Processes')) {
        $Processes = foreach ($p in @(Get-Process -ErrorAction SilentlyContinue | Where-Object { $_.Parent -and $_.Parent.Id -eq $RunnerPid })) {
            $start = $null
            try { $start = $p.StartTime } catch { }
            $bootStart = $null
            if ($null -ne $SinceBoot) {
                try {
                    # Field 22, starttime, in ticks of 1/100 s since boot: the end of that tick.
                    $stat = [IO.File]::ReadAllText("/proc/$($p.Id)/stat")
                    $fields = $stat.Substring($stat.LastIndexOf(')') + 2).Split(' ')
                    $bootStart = ([double]::Parse($fields[19], [Globalization.CultureInfo]::InvariantCulture) + 1) / 100
                }
                catch { }
            }
            [pscustomobject]@{ Id = $p.Id; ParentId = $RunnerPid; Name = $p.ProcessName; StartTime = $start; BootStart = $bootStart }
        }
    }
    $hosts = @('conhost', 'openconsole')
    $found = foreach ($p in @($Processes)) {
        if (-not $p) { continue }
        if ([int] $p.ParentId -ne $RunnerPid -or [int] $p.Id -eq $RunnerPid) { continue }
        $name = ([string] $p.Name).ToLowerInvariant()
        if ($name.EndsWith('.exe')) { $name = $name.Substring(0, $name.Length - 4) }
        if ($hosts -contains $name) { continue }
        if ($null -ne $SinceBoot -and $null -ne $p.BootStart) {
            if ([double] $p.BootStart -lt [double] $SinceBoot) { continue }
        }
        elseif ($null -eq $p.StartTime -or [datetime] $p.StartTime -lt $Since) { continue }
        [int] $p.Id
    }
    return @($found)
}

function Get-BootSeconds {
    <#
        On Linux, the boot clock now, in seconds to the hundredth (/proc/uptime): the clock a
        process's start in /proc/<pid>/stat counts in (Select-AgentProcess). $null elsewhere.
    #>
    if (-not $IsLinux) { return $null }
    try { return [double]::Parse([IO.File]::ReadAllText('/proc/uptime').Split(' ')[0], [Globalization.CultureInfo]::InvariantCulture) }
    catch { return $null }
}

function Test-NativeCommand {
    <#
        Can this process still start a native command? A runner whose console host is gone
        cannot: every start fails with "No process is on the other end of the pipe" (0xE9)
        when it throws, or exits -1073741502 when its output is redirected. Nothing short
        of a new process has a console again.

        Or the start hangs: git.exe waits on the console that is gone (LpcReply) and never
        ends, and so would the runner, before it could leave its stop. So the start is
        bounded: git still inherits this process's console, as `& git` gives it, and a git
        that has not ended in -TimeoutSeconds is stopped and counts as a start that failed.
    #>
    param([int] $TimeoutSeconds = 30)
    $p = $null
    try {
        $exe = (Get-Command git -CommandType Application -ErrorAction Stop | Select-Object -First 1).Source
        $psi = [System.Diagnostics.ProcessStartInfo]::new($exe, '--version')
        $psi.UseShellExecute = $false
        $psi.RedirectStandardOutput = $true
        $p = [System.Diagnostics.Process]::Start($psi)
        $null = $p.StandardOutput.ReadToEndAsync()
        if (-not $p.WaitForExit($TimeoutSeconds * 1000)) {
            try { $p.Kill() } catch { }
            return $false
        }
        return ($p.ExitCode -eq 0)
    }
    catch { return $false }
    finally { if ($p) { $p.Dispose() } }
}

function Get-RunFailureStop {
    <#
        What the stop note says when the run of a target throws. Before the agent was
        launched it is a precondition refusing to start - a tree left dirty by the target
        before is the usual one. After, it is the run failing mid-way: the note names the
        exception, without dirty-tree advice that has nothing to do with it. And when the
        runner can no longer start native commands, a fresh runner is the cure: the stop
        keeps the runner mark, so the watchdog restarts it.
    #>
    param(
        [Parameter(Mandatory)] [string] $Target,
        [string] $Message,
        [bool] $AgentLaunched,
        [bool] $NativeWorks = $true
    )
    if (-not $AgentLaunched) {
        return [pscustomobject]@{
            why = "$Target could not start: $Message"
            next = ("Read what it names above - a tree left dirty by the target before this one is the`n" +
                    "  usual cause, and the fix is to finish or discard that work, not to rerun this target.")
            keepMark = $false
        }
    }
    if (-not $NativeWorks) {
        return [pscustomobject]@{
            why = "$Target stopped mid-run: this runner can no longer start native commands ($Message)"
            next = ("Nothing to do: the watchdog restarts the runner, and a fresh runner has a fresh console.`n" +
                    "  Nothing of $Target is lost: its branch and its conversation are kept. Without a watchdog:  phasekit resume")
            keepMark = $true
        }
    }
    return [pscustomobject]@{
        why = "$Target stopped mid-run on an error: $Message"
        next = ("Nothing of $Target is lost: its branch and its conversation are kept. Once the cause of the`n" +
                "  error is gone,  phasekit resume  carries on the same conversation.")
        keepMark = $false
    }
}

# How long the sequence waits before it resumes the conversation of a target whose run threw
# mid-way, the first time and the second. A third error is the stop (PLAN.md 1.16).
$script:RunErrorWaits = @(30, 120)

function Get-RunErrorWait {
    <#
        After the run of a target threw: the seconds to wait before resuming its conversation,
        or 0 for no resume, which leaves the stop Get-RunFailureStop words. An error mid-run
        passes - "Stream was not readable" stopped three sequences that a plain resume carried
        on - so the first two are resumed. A refusal to start is not resumed: it refuses the
        same way every time. Nor is a runner that can no longer start native commands: a fresh
        runner is its cure. Nor a target with no conversation left to resume. -Count is the
        target's errors mid-run so far, this one included.
    #>
    param([int] $Count, [bool] $AgentLaunched, [bool] $NativeWorks = $true, [bool] $HasSession = $true)
    if (-not $AgentLaunched -or -not $NativeWorks -or -not $HasSession) { return 0 }
    if ($Count -lt 1 -or $Count -gt $script:RunErrorWaits.Count) { return 0 }
    return [int] $script:RunErrorWaits[$Count - 1]
}

function Format-RunError {
    <#
        The whole of an error a run threw, as lines: the exception with its .NET stack and
        inner exceptions, then where in phasekit's own code it was thrown. A stop note kept
        only the message, and "Stream was not readable" stopped the runner three times before
        anything said where it came from.
    #>
    param([Parameter(Mandatory)] [System.Management.Automation.ErrorRecord] $ErrorRecord)
    $lines = [System.Collections.Generic.List[string]]::new()
    foreach ($l in ([string] $ErrorRecord.Exception.ToString()) -split '\r?\n') { if ($l.Trim()) { $lines.Add($l.TrimEnd()) } }
    if ($ErrorRecord.ScriptStackTrace) {
        $lines.Add('where in phasekit:')
        foreach ($l in ([string] $ErrorRecord.ScriptStackTrace) -split '\r?\n') { if ($l.Trim()) { $lines.Add('  ' + $l.TrimEnd()) } }
    }
    return $lines.ToArray()
}

function Write-RunErrorLog {
    <#
        The whole error (Format-RunError) at the end of the log of the attempt that threw, as
        phasekit notes, which every reader of the log already skips. Never throws: it is
        written while a run is failing, and must not be what stops the sequence.
    #>
    param([Parameter(Mandatory)] [string] $LogPath, [Parameter(Mandatory)] [System.Management.Automation.ErrorRecord] $ErrorRecord)
    try {
        Add-LogLine -LogPath $LogPath -Line ''
        Add-LogLine -LogPath $LogPath -Line "$script:NoteMarker The run stopped on an error: $($ErrorRecord.Exception.Message)"
        foreach ($l in (Format-RunError -ErrorRecord $ErrorRecord)) { Add-LogLine -LogPath $LogPath -Line "$script:NoteMarker   $l" }
    }
    catch { }
}

function Stop-StallGuard {
    <# Ends the guard. Returns whether it had found the agent stuck and stopped it. #>
    param($Guard)
    if (-not $Guard) { return $false }
    $Guard.state.stop = $true
    if ($Guard.job) {
        $null = $Guard.job | Wait-Job -Timeout 20
        $Guard.job | Remove-Job -Force -ErrorAction SilentlyContinue
        $Guard.job = $null
    }
    return [bool] $Guard.state.stalled
}

function Invoke-AgentWithLimitRetry {
    <#
        Invoke-AgentRetries, with a prompt too long for a command line passed through a
        file (ConvertTo-PromptFileArgs). The file lives as long as the run, every wait,
        resume and restart included: a conversation resumed after a usage limit may not
        have read it yet. It is removed when the run ends, however it ends.
    #>
    param(
        [Parameter(Mandatory)] $Config,
        [Parameter(Mandatory)] [string] $Phase,
        [Parameter(Mandatory)] [string[]] $FirstArgs,
        [Parameter(Mandatory)] [string] $LogPath,
        [Parameter(Mandatory)] [string] $SessionFile,
        [Parameter(Mandatory)] [string[]] $Common
    )
    $dir = if ($Config.logDir) { [string] $Config.logDir } else { Split-Path -Parent $LogPath }
    $prompted = ConvertTo-PromptFileArgs -ClaudeArgs $FirstArgs -Dir $dir -Target $Phase
    try {
        return (Invoke-AgentRetries -Config $Config -Phase $Phase -FirstArgs $prompted.args `
                -LogPath $LogPath -SessionFile $SessionFile -Common $Common)
    }
    finally {
        if ($prompted.file) { Remove-Item -LiteralPath $prompted.file -Force -ErrorAction SilentlyContinue }
        Close-LoopGuard
    }
}

# The CLIs whose login went in this process: agy, once it asked for a new Google login. A
# sequence skips their models in limitFallback for the rest of the run (Invoke-Auto), since
# every one of them would meet the same refusal, and a person has to log in again.
$script:LoginGone = @{}

function Test-AgentLoginGone {
    <# Whether the CLI that runs -Model has lost its login in this run. #>
    param([string] $Model)
    return $script:LoginGone.ContainsKey((Get-AgentBackend $Model))
}

function Set-AgentLoginGone {
    <#
        Writes down that -Backend's login is gone. The first time, one line in the journal
        and a notice that says how to log in again; after that, nothing more is said.
    #>
    param([Parameter(Mandatory)] [string] $Backend, $Config, [string] $Phase)
    if ($script:LoginGone.ContainsKey($Backend)) { return }
    $script:LoginGone[$Backend] = Get-Date
    $how = 'run  agy  in a terminal, then log in'
    Write-AutoProgress "$Phase : the Antigravity (agy) login is gone - agy models are skipped for the rest of this run. To log in again: $how"
    if ($Config -and $Config.notify) {
        Send-PhaseKitNotice -Kind 'attention' -Title 'phasekit: agy needs a login' `
            -Message "agy asked for a new Google login, so the run goes on without it.`n`nTo log in again: $how."
    }
}

function Invoke-AgentRetries {
    <#
        Runs the agent, and when it stops because the subscription allowance ran out,
        waits and resumes the SAME conversation so it carries on from the task it was on
        instead of restarting the phase. Any other exit stops immediately and shows the
        tail of the log, because "the agent stopped to ask a question" looks exactly like
        a failure from the outside and needs to be readable.

        Three endings are recovered from, and each one needs a different move -
        Get-StopReason names them. The awkward one is a full context window: it is the
        only case where resuming is worse than starting over, because the resume replays
        the transcript that overflowed. There the same target is picked up in a fresh
        conversation, which is safe precisely because phasekit keeps progress in the
        branch, the commits and the ledger rather than in the transcript.
    #>
    param(
        [Parameter(Mandatory)] $Config,
        [Parameter(Mandatory)] [string] $Phase,
        [Parameter(Mandatory)] [string[]] $FirstArgs,
        [Parameter(Mandatory)] [string] $LogPath,
        [Parameter(Mandatory)] [string] $SessionFile,
        [Parameter(Mandatory)] [string[]] $Common
    )

    $script:AgyCredits = [bool] $Config.agyCredits
    $script:LastStopReason = ''
    if ($null -ne $Config.stallMinutes) { $script:StallMinutes = [double] $Config.stallMinutes }
    # The loop guard watches a run that writes code; a reviewer or an arbiter never changes the
    # tree, so for them it would only ever see a loop. Every resume carries $live, which is
    # $Common with the ceiling a loop guard resume raised, until a fresh conversation.
    $live = @($Common)
    $readOnly = (@($FirstArgs) + @($Common)) -contains '--allowedTools'
    $script:LoopGuard = if ($readOnly) { $null }
                        else { New-LoopGuard -Dir ([string] $Config.codeDir) -NoProgressMinutes ([double] $Config.noProgressMinutes) -LogPath $LogPath }
    $exit = Invoke-Agent -ClaudeArgs $FirstArgs -LogPath $LogPath -SessionFile $SessionFile

    $attempt = 0
    $restarts = 0
    $switches = 0
    # A stop by the loop guard is handled even once stalls and waits have used up maxRetries:
    # it is no retry, and left alone it read as a plain exit 1 with nothing said.
    while ($exit -ne 0 -and ($attempt -lt $Config.maxRetries -or ($script:LoopGuard -and $script:LoopGuard.action))) {

        # Stopped by the loop guard (Invoke-Agent): compacted twice in a row with no change to
        # the tree, or noProgressMinutes of work without one. The first two pairs, or the first
        # stretch, resume the same conversation with a nudge, a pair with a higher ceiling too;
        # the third pair, or the second stretch, starts a fresh conversation handed the notes
        # file, counted against maxContextRestarts like a full context window. Not counted
        # against maxRetries: each conversation gets at most three pairs, and this branch
        # always ends in a resume, a fresh conversation or a stop.
        $loop = $script:LoopGuard
        if ($loop -and $loop.action) {
            $action = $loop.action
            $loop.action = ''
            $why = Get-LoopGuardWhy -Guard $loop -Action $action
            $fresh = if ($action -eq 'loop') { $loop.pairs -ge 3 } else { $loop.stretches -ge 2 }
            $loop.looping = $true
            Write-LoopGuardMark -Guard $loop -State 'looping'
            if (-not $fresh) {
                $ceiling = $null
                if ($action -eq 'loop') {
                    $raised = Get-RaisedCeilingArgs -ClaudeArgs $live
                    $live = $raised.args
                    $ceiling = $raised.ceiling
                }
                $what = if ($action -eq 'loop') { "pair $($loop.pairs) of 3" } else { 'first stretch of 2' }
                $higher = if ($ceiling) { ", its context ceiling raised to $ceiling" } else { '' }
                $note = "$script:NoteMarker Loop guard: $Phase $why ($what). Resuming the same conversation with a nudge to write code now$higher."
                Write-Host ''
                Write-Host $note -ForegroundColor Yellow
                Add-Content -LiteralPath $LogPath -Value ''
                Add-Content -LiteralPath $LogPath -Value $note
                Write-AutoProgress ("$Phase : " + $note.Substring($script:NoteMarker.Length + 1))
                $resume = (Get-ResumeArgs -SessionId $script:SessionId) + @('-p', (Get-LoopNudge -Target $Phase -Why $why -Ceiling $ceiling)) + $live
                $exit = Invoke-Agent -ClaudeArgs $resume -LogPath $LogPath -SessionFile $SessionFile
                continue
            }
            $nudged = if ($action -eq 'loop') { 'even after two nudges' } else { 'even after a nudge' }
            if ($restarts -ge $Config.maxContextRestarts) {
                $note = "$script:NoteMarker Loop guard: $Phase $why, $nudged, and has had " +
                        "$restarts fresh conversation(s) of $($Config.maxContextRestarts) already. Stopping: " +
                        'split the target, or narrow what it has to read, then run it again.'
                Write-Host ''
                Write-Host $note -ForegroundColor Red
                Add-Content -LiteralPath $LogPath -Value ''
                Add-Content -LiteralPath $LogPath -Value $note
                Write-AutoProgress ("$Phase : " + $note.Substring($script:NoteMarker.Length + 1))
                if ($Config.notify) {
                    Send-PhaseKitNotice -Kind 'attention' -Title "phasekit: $Phase keeps looping" `
                        -Message "$Phase $why, $nudged and $restarts fresh conversation(s). The run stops here."
                }
                Write-Host "Full log: $LogPath" -ForegroundColor Red
                return $exit
            }
            $restarts++
            $note = "$script:NoteMarker Loop guard: $Phase $why, $nudged. Picking it up in a fresh " +
                    "conversation (restart $restarts of $($Config.maxContextRestarts)), handed its notes file."
            Write-Host ''
            Write-Host $note -ForegroundColor Yellow
            Add-Content -LiteralPath $LogPath -Value ''
            Add-Content -LiteralPath $LogPath -Value $note
            Write-AutoProgress ("$Phase : " + $note.Substring($script:NoteMarker.Length + 1))
            if ($Config.notify) {
                Send-PhaseKitNotice -Kind 'attention' -Title "phasekit: $Phase was looping" `
                    -Message "$Phase $why, $nudged. It goes on in a fresh conversation, handed its notes file."
            }
            Reset-LoopGuard -Guard $loop
            $live = @($Common)
            $script:SessionId = $null
            # The notes make this prompt long: past what a command line holds, it goes through a file.
            $dir = if ($Config.logDir) { [string] $Config.logDir } else { Split-Path -Parent $LogPath }
            $handover = ConvertTo-PromptFileArgs -ClaudeArgs (@('-p', (Get-LoopHandoverPrompt -Config $Config -Target $Phase -Why $why)) + $live) -Dir $dir -Target $Phase
            if ($handover.file) { $loop.promptFiles += $handover.file }
            $exit = Invoke-Agent -ClaudeArgs $handover.args -LogPath $LogPath -SessionFile $SessionFile
            continue
        }

        # Stopped by the stall guard: the conversation is intact up to where it hung, so
        # resume it - a fresh process clears whatever the CLI was waiting on.
        if ($script:LastAgentStalled) {
            $attempt++
            $note = "$script:NoteMarker Resuming the same conversation after the stall (attempt $attempt of $($Config.maxRetries))."
            Write-Host $note -ForegroundColor Yellow
            Add-Content -LiteralPath $LogPath -Value $note
            $resume = (Get-ResumeArgs -SessionId $script:SessionId) + @('-p', $script:ContinuePrompt) + $live
            $exit = Invoke-Agent -ClaudeArgs $resume -LogPath $LogPath -SessionFile $SessionFile
            continue
        }

        # -Tail and -Raw are mutually exclusive on Get-Content, so join the lines by hand.
        $tail = if (Test-Path $LogPath) { Get-LastAttemptTail -Lines @(Get-Content -LiteralPath $LogPath -Tail 40) } else { '' }
        $signal = Get-LimitSignal -LogTail $tail
        $reason = Get-StopReason -LogTail $tail

        # A restart that overflows again is not a recovery, it is a loop that spends the
        # whole allowance re-reading the same plan. Two restarts cover a target that
        # genuinely needs more than one window; a third means the target is too big to be
        # done this way, and resizing it is a person's decision, not a retry's.
        if ($reason -eq 'context' -and $restarts -ge $Config.maxContextRestarts) {
            Write-Host ''
            Write-Host "The conversation outgrew its context window $restarts times on this target." -ForegroundColor Red
            Write-Host 'Starting it again would spend the allowance re-reading the same plan.' -ForegroundColor Red
            Write-Host 'Split the target, or narrow what it has to read, then run it again.' -ForegroundColor Red
            Write-Host ''
            Write-Host "Full log: $LogPath" -ForegroundColor Red
            return $exit
        }

        # agy's login is gone: no wait brings it back, and it is the same for every agy model.
        # Said once, in the journal and as a notice; the sequence skips agy from here on.
        if ($reason -eq 'auth' -and $script:LastAgentBackend -eq 'agy') {
            Set-AgentLoginGone -Backend 'agy' -Config $Config -Phase $Phase
        }

        # A Claude account's allowance ran out, or its login did. Write it down, so no later
        # switch comes back to it too soon; then, with "switchAccounts", carry on at once
        # under an account that is not spent, in the same conversation. That comes before
        # limitFallback: the same model, the same conversation, nothing to hand over.
        if ($reason -in @('limit', 'auth') -and $script:LastAgentBackend -eq 'claude') {
            $spent = Get-ActiveAccount
            $until = if ($reason -eq 'auth') {
                # Until someone logs in again, which phasekit cannot see; `phasekit account
                # <name>` by hand clears it sooner.
                (Get-Date).AddHours(6)
            } else {
                $announced = Get-ResetWaitMinutes -LogTail $signal
                (Get-Date).AddMinutes($(if ($announced) { $announced } else { $Config.waitMinutes }))
            }
            if ($spent.name -and $spent.name -ne '(environment)') {
                try { Set-AccountLimited -Name $spent.name -Until $until } catch { }
            }
            $free = if ($Config.switchAccounts -and $switches -lt 2 * @(Get-ClaudeAccounts).Count) {
                Select-FreeAccount -Exclude $spent.name
            }
            if ($free) {
                $switches++
                Set-ActiveAccount -Name $free.name | Out-Null
                $what = if ($reason -eq 'auth') { "The login of account $($spent.name) has expired (log in again to use it)." }
                        else { "Usage limit reached on account $($spent.name) (back ~$($until.ToString('HH:mm')))." }
                $note = "$script:NoteMarker $what Carrying on now under account $($free.name), in the same conversation."
                Write-Host ''
                Write-Host $note -ForegroundColor Yellow
                Add-Content -LiteralPath $LogPath -Value ''
                Add-Content -LiteralPath $LogPath -Value $note
                $resume = (Get-ResumeArgs -SessionId $script:SessionId) + @('-p', $script:ContinuePrompt) + $live
                $exit = Invoke-Agent -ClaudeArgs $resume -LogPath $LogPath -SessionFile $SessionFile
                continue
            }
        }

        # A spent allowance with somewhere else to go: `phasekit auto` hands the target to
        # the next model in limitFallback (another CLI, another quota) instead of waiting.
        # Only the sequence asks for this; a run by hand waits as it always did.
        # A login that expired is the same for that: another CLI has its own.
        if ($reason -in @('limit', 'auth') -and $script:AllowLimitFallback -and @($Config.limitFallback).Count -gt 0) {
            $why = if ($reason -eq 'auth' -and $script:LastAgentBackend -eq 'agy') { 'The Antigravity (agy) login is gone; agy is skipped for the rest of this run.' }
                   elseif ($reason -eq 'auth') { 'The account''s login has expired.' } else { 'Usage limit reached.' }
            $note = "$script:NoteMarker $why Handing the target to the next model in limitFallback instead of waiting."
            Write-Host ''
            Write-Host $note -ForegroundColor Yellow
            Add-Content -LiteralPath $LogPath -Value ''
            Add-Content -LiteralPath $LogPath -Value $note
            $script:LimitFallbackPending = $true
            # The list as this run's config has it: the sequence may have read its own
            # copy before phasekit.json changed on the branch this target runs on.
            $script:LimitFallbackList = @($Config.limitFallback)
            return $exit
        }

        if ($reason -eq 'auth' -and $script:LastAgentBackend -eq 'agy') {
            Write-Host ''
            Write-Host 'The Antigravity (agy) login is gone. Waiting would change nothing.' -ForegroundColor Red
            Write-Host 'Log in again, then carry on:' -ForegroundColor Red
            Write-Host '    agy      in a terminal, then log in' -ForegroundColor Cyan
            Write-Host "    phasekit continue $Phase" -ForegroundColor Cyan
            Write-Host "Full log: $LogPath" -ForegroundColor Red
            $script:LastStopReason = 'auth'
            return $exit
        }

        if ($reason -eq 'auth') {
            $who = (Get-ActiveAccount).name
            Write-Host ''
            Write-Host "The Claude login has expired (account $who). Waiting would change nothing." -ForegroundColor Red
            Write-Host 'Log in again, then carry on:' -ForegroundColor Red
            Write-Host "    `$env:CLAUDE_CONFIG_DIR = '$((Get-ActiveAccount).dir)'; claude      then /login" -ForegroundColor Cyan
            Write-Host "    phasekit continue $Phase" -ForegroundColor Cyan
            Write-Host "Full log: $LogPath" -ForegroundColor Red
            $script:LastStopReason = 'auth'
            return $exit
        }

        if ($reason -eq 'stop') {
            Write-Host ''
            Write-Host "Stopped for a reason that is neither a usage limit nor a dropped connection (exit $exit)." -ForegroundColor Red
            Write-Host 'Last lines of the log — an agent that stops to ask a question looks like this too:' -ForegroundColor Red
            Write-Host $(if ($signal) { $signal } else { $tail })
            Write-Host ''
            Write-Host "Full log: $LogPath" -ForegroundColor Red
            Write-Host "Answer it without losing its context:  phasekit reply $Phase -Text `"your answer`"" -ForegroundColor Cyan
            return $exit
        }

        $attempt++

        if ($reason -eq 'context') {
            # Not a resume. --resume replays the transcript that overflowed, so it would
            # fail again on the first turn and burn a retry doing it. A fresh conversation
            # with the continue prompt reads the ledger, the gates and the git log, which
            # is where the progress actually is.
            $restarts++
            $note = "$script:NoteMarker Context window full. Picking the same target up in a fresh " +
                    "conversation (restart $restarts of $($Config.maxContextRestarts)) - the branch, " +
                    'the commits and the ledger carry what was done.'
            Write-Host ''
            Write-Host $note -ForegroundColor Yellow
            Add-Content -LiteralPath $LogPath -Value ''
            Add-Content -LiteralPath $LogPath -Value $note

            # Clearing the pinned id makes the stream reader record the new conversation's
            # id the moment it arrives, so a later `phasekit reply` reaches the live one
            # rather than the transcript that was abandoned.
            $script:SessionId = $null
            # A new conversation: the loop guard counts its compactions from nothing.
            Reset-LoopGuard -Guard $script:LoopGuard
            $live = @($Common)
            $exit = Invoke-Agent -ClaudeArgs (@('-p', $script:ContinuePrompt) + $Common) `
                -LogPath $LogPath -SessionFile $SessionFile
            continue
        }

        if ($reason -eq 'transient') {
            # The link dropped, not the allowance. Waiting out a usage-limit interval here
            # would idle half an hour over a fault that is usually gone in seconds, and
            # stopping would hand an unattended sequence back to someone who is asleep.
            # Back off briefly and resume: the session id is pinned, so nothing is re-done.
            $wait = [Math]::Min(5, $attempt)
            $resumeAt = (Get-Date).AddMinutes($wait).ToString('HH:mm')
            $note = "$script:NoteMarker Connection dropped. Waiting $wait min, resuming at ~$resumeAt (attempt $attempt of $($Config.maxRetries))."
        }
        else {
            $announced = Get-ResetWaitMinutes -LogTail $signal
            $wait = if ($announced) { $announced } else { $Config.waitMinutes }
            $source = if ($announced) { 'until the announced reset' } else { 'fixed interval' }
            $resumeAt = (Get-Date).AddMinutes($wait).ToString('HH:mm')
            $note = "$script:NoteMarker Usage limit reached. Waiting $wait min ($source), resuming at ~$resumeAt (attempt $attempt of $($Config.maxRetries))."
            # Only a spent Claude allowance is worth leaving for another account; a dropped
            # link is the same on all of them, and agy's quota is not a Claude account's.
            $waitAccount = if ($script:LastAgentBackend -eq 'claude') { (Get-ActiveAccount).name } else { '' }
            if ($waitAccount -and @(Get-ClaudeAccounts).Count -gt 1) {
                $note += " Or carry on now under another account:  phasekit account next"
            }
        }
        Write-Host ''
        Write-Host $note -ForegroundColor Yellow
        # Into the log too, so `phasekit logs -Follow` shows a run that is waiting rather
        # than a log that simply stopped; and into the journal, which is where a person looks
        # first. Measured 2026-11-19: a wait the machine slept through for 16 hours had no
        # line there, and read as a runner that had stopped without a word.
        Add-Content -LiteralPath $LogPath -Value ''
        Add-Content -LiteralPath $LogPath -Value $note
        Write-AutoProgress ("$Phase : " + $note.Substring($script:NoteMarker.Length + 1))

        Set-MachineAwake
        try {
            $account = if ($reason -eq 'transient') { '' } else { $waitAccount }
            Wait-UntilDeadline -Deadline (Get-Date).AddMinutes($wait) -LogPath $LogPath -Account $account `
                -SwitchAccounts:([bool] $Config.switchAccounts)
        }
        finally { Set-MachineAwake -Off }

        $resume = (Get-ResumeArgs -SessionId $script:SessionId) + @('-p', $script:ContinuePrompt) + $live
        $exit = Invoke-Agent -ClaudeArgs $resume -LogPath $LogPath -SessionFile $SessionFile
    }

    return $exit
}

# ---------------------------------------------------------------------------
# Compaction: the context notice and the loop guard (PLAN.md 1.15)
# ---------------------------------------------------------------------------
#
# Measured 2026-11-21/22: one target ran 13 hours, made 515 tool calls, was compacted 30 times
# and wrote nothing. After a compaction Claude Code brings back at most five recent files, and
# one over 5,000 tokens only as a path
# (https://code.claude.com/docs/en/context-window#what-survives-compaction), so the agent read
# the same sources again, filled the window again and was compacted again. Nothing noticed: the
# stall guard watches silence, and this agent was never silent.

# The script a run's SessionStart hook calls: this installation's own.
$script:PhaseKitScript = Join-Path (Split-Path -Parent $PSScriptRoot) 'bin' 'phasekit.ps1'

# Claude Code caps a hook's plain output at 10,000 characters, and over that the context gets
# a file path and a 2,000-character preview instead (https://code.claude.com/docs/en/hooks). So
# the notice the hook prints stays under it, its notes giving way first. A hand-over prompt has
# no such cap: there the notes are cut at NotesMax.
$script:HookOutputMax = 9500
$script:NotesMax = 30000
# The highest ceiling a loop guard resume raises to: below the ~967K at which a 1M-window model
# compacts by itself (https://code.claude.com/docs/en/model-config#default-auto-compact-thresholds).
$script:LoopCeilingMax = 900000

# The loop guard of the run in progress (New-LoopGuard), read by Invoke-Agent's stream reader.
$script:LoopGuard = $null

function Get-NotesFile {
    <# The target's notes file: the agent's working memory, git-ignored, kept by the agent. #>
    param([Parameter(Mandatory)] $Config, [Parameter(Mandatory)] [string] $Target)
    return (Join-Path $Config.workingDir (Get-NotesFileName -Target $Target))
}

function Get-NotesFileName {
    <# The notes file as the agent is told it: relative to where it runs. #>
    param([Parameter(Mandatory)] [string] $Target)
    return ".phasekit/notes/phase-$($Target -replace '[^\w.-]', '_').md"
}

function Get-TreeFingerprint {
    <#
        The working tree as the loop guard compares it: HEAD, the porcelain status with every
        untracked file listed (-uall), and the size and last write time of each file it lists.
        The status alone names a file's state, not its content: ` M lib.ps1`, `?? notes.txt`
        and `?? src/` stay the same while the agent keeps writing them, and a working agent
        looked like a looping one. -z, so that no name comes quoted. Read with
        --no-optional-locks: a plain status takes index.lock to refresh the index, and the
        agent's own `git commit` at that moment failed on it (measured with the fake claude).
    #>
    param([Parameter(Mandatory)] [string] $Dir)
    $head = @(git -C $Dir rev-parse HEAD 2>$null) -join ''
    # Porcelain paths are relative to the top of the repository, whatever -C names.
    $top = @(git -C $Dir rev-parse --show-toplevel 2>$null) -join ''
    if (-not $top) { $top = $Dir }
    $entries = (@(git -C $Dir --no-optional-locks status --porcelain -z -uall 2>$null) -join "`n") -split "`0"
    $parts = [System.Collections.Generic.List[string]]::new()
    for ($i = 0; $i -lt $entries.Count; $i++) {
        $entry = $entries[$i]
        if ($entry.Length -lt 4) { continue }
        $stamp = '-'
        try {
            $file = [System.IO.FileInfo]::new((Join-Path $top $entry.Substring(3)))
            if ($file.Exists) { $stamp = "$($file.Length)@$($file.LastWriteTimeUtc.Ticks)" }
        }
        catch { $stamp = '-' }
        $parts.Add("$entry|$stamp")
        # A rename or a copy names its source next: part of this entry, not one of its own.
        if ($entry.Substring(0, 2) -cmatch '[RC]') { $i++ }
    }
    return "$head|$($parts -join "`n")"
}

function Get-ContextNotice {
    <#
        What an agent is told right after a compaction or a resume (its SessionStart hook runs
        `phasekit context-notice`), and what a fresh conversation the loop guard starts is
        handed: a short rule, the tree, what the branch changed since its base, and the
        target's notes file. The notes are cut at -MaxNotes characters; with -MaxChars the
        whole text stays under that, the notes giving way first.
    #>
    param(
        [Parameter(Mandatory)] $Config,
        [Parameter(Mandatory)] [string] $Target,
        [string] $Source = 'compact',
        [int] $MaxChars = 0,
        [int] $MaxNotes = $script:NotesMax
    )
    $inv = [cultureinfo]::InvariantCulture
    $rel = Get-NotesFileName -Target $Target
    $dir = $Config.codeDir
    $when = switch ($Source) { 'compact' { 'after a compaction' } 'resume' { 'on a resume' } default { 'on a hand-over' } }
    $o = [Text.StringBuilder]::new()
    [void] $o.AppendLine("PHASEKIT CONTEXT NOTICE (task $Target, $when).")
    [void] $o.AppendLine('RULES FROM NOW ON:')
    [void] $o.AppendLine('1. Do NOT re-read sources you already studied. A large file survives a compaction only as a')
    [void] $o.AppendLine('   path: reading it again fills the context again, and you are compacted again before you write code.')
    [void] $o.AppendLine("2. Your memory is the notes file $rel (git-ignored, it survives everything). If it exists")
    [void] $o.AppendLine('   it is printed below: trust it. If not, create it NOW: the goal of the task, the files and')
    [void] $o.AppendLine('   functions to change (path:line and signature), what is done, what is next. Keep it current.')
    [void] $o.AppendLine('3. Write code now, in small pieces: one function or file, then only its tests, then the notes.')
    [void] $o.AppendLine('4. Read a big source you still need through a subagent that returns only the facts you need.')

    $status = @(git -C $dir --no-optional-locks status --short 2>$null)
    [void] $o.AppendLine('Working tree now (git status --short):')
    foreach ($l in @($status | Select-Object -First 40)) { [void] $o.AppendLine("  $l") }
    if ($status.Count -gt 40) { [void] $o.AppendLine("  ... and $($status.Count - 40) more") }
    if (-not $status) { [void] $o.AppendLine('  (clean)') }

    $baseFile = Join-Path $Config.logDir ("phase-{0}.base" -f ($Target -replace '[^\w.-]', '_'))
    $base = ''
    if (Test-Path -LiteralPath $baseFile) { $base = ([string] (Get-Content -LiteralPath $baseFile -TotalCount 1)).Trim() }
    if (-not $base) { try { $base = Get-MainBranch -Config $Config } catch { $base = '' } }
    if ($base) {
        $stat = @(git -C $dir --no-optional-locks diff --stat $base 2>$null)
        $shown = if ($base -match '^[0-9a-f]{40}$') { $base.Substring(0, 7) } else { $base }
        [void] $o.AppendLine("Changes on this branch (git diff --stat $shown):")
        if ($stat.Count -gt 30) { $stat = @($stat | Select-Object -First 29) + @("... and more; the last line: $($stat[-1].Trim())") }
        foreach ($l in $stat) { [void] $o.AppendLine("  $(([string] $l).Trim())") }
        if (-not $stat) { [void] $o.AppendLine('  (none yet)') }
    }

    $head = $o.ToString()
    $notesPath = Get-NotesFile -Config $Config -Target $Target
    if (-not (Test-Path -LiteralPath $notesPath)) {
        return $head + "($rel does not exist yet: create it now.)"
    }
    $text = [IO.File]::ReadAllText($notesPath, [Text.UTF8Encoding]::new($false))
    $rule = "----- $rel -----`n"
    $limit = $MaxNotes
    if ($MaxChars -gt 0) { $limit = [Math]::Min($limit, [Math]::Max(0, $MaxChars - $head.Length - $rule.Length - 120)) }
    if ($text.Length -gt $limit) {
        $text = $text.Substring(0, $limit) + "`n[... the notes are cut here, at $($limit.ToString('N0', $inv)) characters: keep them shorter]"
    }
    return $head + $rule + $text
}

function Get-ContextHookSettings {
    <#
        The --settings JSON a run gets: a SessionStart hook that prints the context notice after
        every compaction ("compact") and every resume ("resume"). What a SessionStart hook prints
        is added to the context (https://code.claude.com/docs/en/hooks-guide#re-inject-context-after-compaction).
        Hooks from --settings are added to the project's own, which stay as they are.
    #>
    param([Parameter(Mandatory)] $Config, [Parameter(Mandatory)] [string] $Target)
    $q = { param($s) '"' + (([string] $s) -replace '\\', '/') + '"' }
    $policy = if ($IsWindows) { ' -ExecutionPolicy Bypass' } else { '' }
    $configPath = Join-Path $Config.configDir (Split-Path -Leaf $Config.configPath)
    $entries = foreach ($source in @('compact', 'resume')) {
        $command = "$(& $q (Get-Process -Id $PID).Path) -NoProfile$policy -File $(& $q $script:PhaseKitScript) " +
                   "context-notice $(& $q $Target) $source -Config $(& $q $configPath)"
        [ordered]@{ matcher = $source; hooks = @([ordered]@{ type = 'command'; command = $command; timeout = 30 }) }
    }
    return ([ordered]@{ hooks = [ordered]@{ SessionStart = @($entries) } } | ConvertTo-Json -Compress -Depth 6)
}

function New-LoopGuard {
    <#
        The loop guard of one run, or $null without a tree to watch. Invoke-Agent's stream reader
        feeds it every compaction (Step-LoopGuardCompaction) and, as lines arrive, the progress
        watchdog (Step-LoopGuardWatch); either can ask Invoke-AgentRetries to set the agent back
        to work. Progress is any change to HEAD or to the porcelain status.
    #>
    param([string] $Dir, [double] $NoProgressMinutes = 0, [string] $LogPath = '')
    if (-not $Dir) { return $null }
    return [pscustomobject]@{
        dir = $Dir; noProgressMinutes = $NoProgressMinutes; logPath = $LogPath
        print = (Get-TreeFingerprint -Dir $Dir)
        lastCompactPrint = $null    # the tree at the previous compaction; $null after an action
        compactions = 0; pairs = 0; stretches = 0
        idleSeconds = 0.0; segmentStart = $null; lastCheck = $null
        action = ''                 # what the guard asked for in this attempt: 'loop' or 'idle'
        looping = $false            # acting, until the tree changes
        promptFiles = @()
    }
}

function Reset-LoopGuard {
    <# A fresh conversation: its compactions and its stretches count from nothing again. #>
    param($Guard)
    if (-not $Guard) { return }
    $Guard.lastCompactPrint = $null
    $Guard.compactions = 0; $Guard.pairs = 0; $Guard.stretches = 0
    $Guard.idleSeconds = 0.0
}

function Write-LoopGuardMark {
    <# The guard's state, in the log, for `phasekit status` and the dashboard. #>
    param($Guard, [Parameter(Mandatory)] [string] $State)
    if (-not $Guard -or -not $Guard.logPath) { return }
    try { Add-LogLine -LogPath $Guard.logPath -Line ('{"type":"phasekit","subtype":"loop_guard","state":"' + $State + '"}') } catch { }
}

function Set-LoopGuardProgress {
    <# The tree changed: the agent is writing, and whatever the guard was counting starts again. #>
    param($Guard, [string] $Print)
    $Guard.print = $Print
    $Guard.pairs = 0; $Guard.stretches = 0
    $Guard.idleSeconds = 0.0
    if ($Guard.segmentStart) { $Guard.segmentStart = Get-Date }
    if ($Guard.looping) {
        $Guard.looping = $false
        Write-LoopGuardMark -Guard $Guard -State 'working'
        $note = "$script:NoteMarker Loop guard: the tree changed, the agent is writing again."
        Write-Host $note -ForegroundColor DarkGray
        try { Add-LogLine -LogPath $Guard.logPath -Line $note } catch { }
    }
}

function Step-LoopGuardCompaction {
    <# One compaction. 'loop' when it is the second in a row with no change to the tree. #>
    param($Guard)
    $Guard.compactions++
    $print = Get-TreeFingerprint -Dir $Guard.dir
    if ($print -ne $Guard.print) { Set-LoopGuardProgress -Guard $Guard -Print $print }
    if ($null -ne $Guard.lastCompactPrint -and $print -eq $Guard.lastCompactPrint) {
        # The next pair is two new compactions.
        $Guard.lastCompactPrint = $null
        $Guard.pairs++
        return 'loop'
    }
    $Guard.lastCompactPrint = $print
    return ''
}

function Step-LoopGuardWatch {
    <#
        The progress watchdog, as a line arrives: 'idle' once the agent has worked
        noProgressMinutes - this run's attempts only, so no usage-limit wait - with no change to
        the tree. Looks at the tree at most every tenth of that, and never more than every 30 s.
    #>
    param($Guard, [datetime] $Now = (Get-Date))
    if (-not ($Guard.noProgressMinutes -gt 0) -or -not $Guard.segmentStart) { return '' }
    $every = [Math]::Max(1.0, [Math]::Min(30.0, $Guard.noProgressMinutes * 6))
    if ($Guard.lastCheck -and ($Now - $Guard.lastCheck).TotalSeconds -lt $every) { return '' }
    $Guard.lastCheck = $Now
    $print = Get-TreeFingerprint -Dir $Guard.dir
    if ($print -ne $Guard.print) { Set-LoopGuardProgress -Guard $Guard -Print $print; return '' }
    $worked = $Guard.idleSeconds + ($Now - $Guard.segmentStart).TotalSeconds
    if ($worked / 60 -lt $Guard.noProgressMinutes) { return '' }
    $Guard.idleSeconds = 0.0
    $Guard.segmentStart = $Now
    $Guard.stretches++
    return 'idle'
}

function Test-CompactionLine {
    <# Whether a line of the agent's stream is Claude Code's compact_boundary event. #>
    param([AllowEmptyString()] [string] $Line)
    if (-not $Line.TrimStart().StartsWith('{') -or -not $Line.Contains('compact_boundary')) { return $false }
    try { $ev = $Line | ConvertFrom-Json } catch { return $false }
    return ($ev.type -eq 'system' -and $ev.subtype -eq 'compact_boundary')
}

function Get-RaisedCeilingArgs {
    <#
        The arguments with --autocompact at 1.5 times its value, at most LoopCeilingMax and never
        lower than it was. Unchanged, with no ceiling, when there is no number to raise ('auto').
    #>
    param([Parameter(Mandatory)] [AllowEmptyCollection()] [string[]] $ClaudeArgs)
    $a = [string[]] $ClaudeArgs.Clone()
    $i = [array]::IndexOf($a, '--autocompact')
    $n = 0L
    if ($i -lt 0 -or $i + 1 -ge $a.Count -or -not [int64]::TryParse($a[$i + 1], [ref] $n)) {
        return [pscustomobject]@{ args = $a; ceiling = $null }
    }
    $raised = [int64] [Math]::Max($n, [Math]::Min([double] $script:LoopCeilingMax, [Math]::Floor($n * 1.5)))
    $a[$i + 1] = $raised.ToString([cultureinfo]::InvariantCulture)
    return [pscustomobject]@{ args = $a; ceiling = $raised }
}

function Get-LoopGuardWhy {
    <# What the guard saw, in words, for the notes and the prompts. #>
    param($Guard, [string] $Action)
    if ($Action -eq 'loop') { return 'was compacted twice in a row with no change to the files' }
    $m = ([double] $Guard.noProgressMinutes).ToString([cultureinfo]::InvariantCulture)
    return "worked $m min with no change to the files and no new commit"
}

function Get-LoopNudge {
    <# The prompt of the resume the loop guard starts: you are looping, write code now. #>
    param([Parameter(Mandatory)] [string] $Target, [Parameter(Mandatory)] [string] $Why, $Ceiling)
    $c = if ($Ceiling) { " The context ceiling of this conversation is now $Ceiling tokens." } else { '' }
    # $Why is said of the target ("was compacted ...", "worked ..."): here of the agent.
    $who = if ($Why.StartsWith('was ')) { 'your context' } else { 'you' }
    return ("PHASEKIT LOOP GUARD: $who $Why. You are looping: you read, the context fills, it is " +
            "compacted, and you read the same sources again without writing anything. Stop reading. " +
            "Your memory is the notes file $(Get-NotesFileName -Target $Target): trust it, and do not " +
            'read again what it already says. In your very next step write the first piece of code of ' +
            'the task, one function or one file, then run only its tests and update the notes. A small ' +
            "working piece on disk is worth more than a complete plan in memory.$c Then carry on with " +
            'the task under the same rules as before.')
}

function Get-LoopHandoverPrompt {
    <# The prompt of the fresh conversation the loop guard starts: the continue prompt, why, the notes. #>
    param([Parameter(Mandatory)] $Config, [Parameter(Mandatory)] [string] $Target, [Parameter(Mandatory)] [string] $Why)
    return ($script:ContinuePrompt + "`n`n" +
            "PHASEKIT LOOP GUARD: the conversation before this one $Why, even after being told it was " +
            'looping, so it was stopped and you take the task over. What it learned is in its notes ' +
            'file, printed below with the state of the tree: trust them, do not read again the sources ' +
            "they describe, and write the first piece of code early.`n`n" +
            (Get-ContextNotice -Config $Config -Target $Target -Source 'handover'))
}

function Close-LoopGuard {
    <# The run is over: a guard still acting says so in the log, and its prompt files go. #>
    $g = $script:LoopGuard
    $script:LoopGuard = $null
    if (-not $g) { return }
    if ($g.looping) { Write-LoopGuardMark -Guard $g -State 'ended' }
    foreach ($f in @($g.promptFiles)) { if ($f) { Remove-Item -LiteralPath $f -Force -ErrorAction SilentlyContinue } }
}

function Get-CompactionSummary {
    <#
        Per target, over all its logs: how many times its conversations were compacted, and
        whether the loop guard is acting on it now (the last mark of its newest log says so).
        Only targets compacted at least once, or looping, are listed.
    #>
    # -Target: that target's logs only (the dashboard, every refresh).
    param([string] $LogDir, [string] $Target)
    $rows = [ordered]@{}
    if (-not $LogDir -or -not (Test-Path -LiteralPath $LogDir)) { return $rows }
    $pattern = '^\{"type":"(system","subtype":"compact_boundary"|phasekit","subtype":"loop_guard","state":"(?<s>\w+)")'
    $filter = if ($Target) { "phase-$($Target -replace '[^\w.-]', '_')-*.log" } else { 'phase-*.log' }
    foreach ($f in @(Get-ChildItem -LiteralPath $LogDir -Filter $filter -File -ErrorAction SilentlyContinue | Sort-Object Name)) {
        if ($f.Name -notmatch '^phase-(?<t>.+)-\d{8}-\d{6}\.log$') { continue }
        $t = $Matches['t']
        $n = 0; $state = ''
        foreach ($m in @(Select-String -LiteralPath $f.FullName -Pattern $pattern -ErrorAction SilentlyContinue)) {
            $s = $m.Matches[0].Groups['s']
            if ($s.Success) { $state = $s.Value } else { $n++ }
        }
        if (-not $rows.Contains($t)) { $rows[$t] = [pscustomobject]@{ target = $t; compactions = 0; looping = $false } }
        $rows[$t].compactions += $n
        # The newest log decides; names sort by their timestamp.
        $rows[$t].looping = ($state -eq 'looping')
    }
    $out = [ordered]@{}
    foreach ($k in $rows.Keys) { if ($rows[$k].compactions -gt 0 -or $rows[$k].looping) { $out[$k] = $rows[$k] } }
    return $out
}

function Format-CompactionNote {
    <# "  (3 compactions)", "  (1 compaction, looping)", or '' for a target never compacted. #>
    param($Row)
    if (-not $Row) { return '' }
    $parts = @()
    if ($Row.compactions -gt 0) { $parts += "$($Row.compactions) compaction$(if ($Row.compactions -ne 1) { 's' })" }
    if ($Row.looping) { $parts += 'looping' }
    if (-not $parts) { return '' }
    return "  ($($parts -join ', '))"
}

# ---------------------------------------------------------------------------
# Merging a finished phase
# ---------------------------------------------------------------------------

function Get-MainBranch {
    <#
        The branch a finished phase merges into. Configurable, because guessing wrong here
        is the one mistake in this tool that writes to a branch people pull from.
    #>
    param($Config)

    if ($Config.PSObject.Properties.Name -contains 'mainBranch' -and $Config.mainBranch) {
        return $Config.mainBranch
    }
    $head = git -C $Config.codeDir symbolic-ref --quiet --short refs/remotes/origin/HEAD 2>$null
    if ($head) { return ($head -replace '^origin/', '') }
    foreach ($candidate in @('main', 'master')) {
        if (git -C $Config.codeDir rev-parse --verify --quiet $candidate) { return $candidate }
    }
    throw 'Cannot work out the main branch. Set "mainBranch" in phasekit.json.'
}

function Invoke-GitPushWithRetry {
    <#
        A push during an unattended run, retried when the failure is the network
        and refused immediately when it is a decision.

        The two are not the same thing and must not share an outcome. A dropped
        connection or a momentarily unreachable host is worth another attempt in
        fifteen seconds; it cost an entire 32-target sequence once, stopped at the
        first task with "push failed" while the very next `git push` by hand
        succeeded. A rejected push is the opposite: the remote has moved, or the
        branch is protected, or the credentials are gone. Retrying that is at best
        noise and at worst the beginning of an argument with a diverged remote
        that only a person should settle — so it stops on the first answer.

        Returns the exit code as the ONLY thing written to the output stream:
        everything the user reads goes through Write-Host. Read it at the call
        site as @(Invoke-GitPushWithRetry ...)[-1], the way the merge result is.
    #>
    param(
        [Parameter(Mandatory)] [string] $RepoDir,
        [int] $MaxAttempts = 4
    )

    # Everything here is a decision, a misconfiguration or a missing credential:
    # the second attempt fails exactly like the first, so a retry only delays the
    # report. "Could not resolve host" is deliberately NOT in this list — a name
    # that will not resolve now often resolves a minute later, which is the whole
    # case this retry exists for.
    $refused = 'rejected|non-fast-forward|fetch first|protected branch|pre-receive hook declined|' +
               'Permission denied|Authentication failed|could not read Username|' +
               'has no upstream branch|No configured push destination|src refspec|Repository not found|' +
               'does not appear to be a git repository'

    for ($attempt = 1; $attempt -le $MaxAttempts; $attempt++) {
        $out = (git -C $RepoDir push 2>&1 | Out-String)
        $code = $LASTEXITCODE
        if ($out.Trim()) { Write-Host $out.TrimEnd() }
        if ($code -eq 0) { return 0 }

        if ($out -match $refused) {
            Write-Host '  The remote refused the push. Not retrying: this needs a person.' -ForegroundColor Yellow
            return $code
        }
        if ($attempt -eq $MaxAttempts) {
            Write-Host ("  Push failed {0} times; giving up." -f $MaxAttempts) -ForegroundColor Yellow
            return $code
        }

        $wait = 15 * $attempt
        Write-Host ("  Push failed (attempt {0} of {1}) and the reason looks transient; retrying in {2}s." `
                    -f $attempt, $MaxAttempts, $wait) -ForegroundColor Yellow
        Start-Sleep -Seconds $wait
    }
    return 1
}

function Invoke-GitChecked {
    <#
        Run git with merged output and throw if it exits non-zero.
    #>
    param(
        [Parameter(Mandatory)] [string] $RepoDir,
        [Parameter(Mandatory)] [string[]] $GitArgs
    )
    $out = @(& git -C $RepoDir @GitArgs 2>&1 | ForEach-Object { "$_" })
    if ($LASTEXITCODE -ne 0) {
        $detail = ($out -join "`n").Trim()
        $msg = "git $($GitArgs -join ' ') failed (exit $LASTEXITCODE)"
        if ($detail) { $msg = "$msg`: $detail" }
        throw $msg
    }
}

function Get-NotesRepo {
    <#
        The working repository, when it is a different one from the code repository — the
        plan-in-a-separate-notes-repo layout. Returns $null when they are the same repo,
        or when workingDir is not a repo at all.

        It matters because a phase's work does not have to land in the code repository. A
        documentation task can be entirely a notes-repo task, and measuring it by commits
        on the code branch reports a success as "the branch has no commits on it".
    #>
    param([Parameter(Mandatory)] $Config)

    $root = { param($d)
        if (-not $d -or -not (Test-Path $d)) { return $null }
        $r = git -C $d rev-parse --show-toplevel 2>$null
        if ($LASTEXITCODE -ne 0 -or -not $r) { return $null }
        return (Resolve-Path $r.Trim()).Path
    }

    # Anchored on the plan, not on workingDir. In the split layout workingDir is the
    # *common parent* of the two checkouts and is typically not a repository at all, while
    # the plan is by definition inside the notes repo — so this is both the correct
    # question and the one that has an answer.
    $notes = & $root (Split-Path -Parent $Config.plan)
    $code = & $root $Config.codeDir
    if (-not $notes -or $notes -eq $code) { return $null }
    return $notes
}

function Test-PhaseReady {
    <#
        Everything that must be true before a phase branch is allowed to become the truth.
        These are exactly the checks a human does when they bother: gates green on the
        branch itself, nothing uncommitted, every task in the phase ticked, and at least
        one commit to show for it.

        Returns a report object. It never merges and never modifies anything.
    #>
    param(
        [Parameter(Mandatory)] $Config,
        [Parameter(Mandatory)] [string] $Phase,

        # For a target whose whole job is outside both repositories — retiring a
        # repository on the host, say. Producing no commit is then the expected outcome,
        # and only a target that says so in the config gets the exemption.
        [switch] $AllowNoCommits
    )

    $branch = "$($Config.branchPrefix)$Phase"
    $problems = New-Object System.Collections.Generic.List[string]

    if (-not (git -C $Config.codeDir rev-parse --verify --quiet $branch)) {
        $problems.Add("branch $branch does not exist")
        return [pscustomobject]@{ ok = $false; branch = $branch; problems = $problems; commits = @() }
    }

    $current = (git -C $Config.codeDir branch --show-current).Trim()
    if ($current -ne $branch) { $problems.Add("not on $branch (currently on $current)") }

    $dirty = @(git -C $Config.codeDir status --porcelain)
    if ($dirty.Count -gt 0) {
        $problems.Add("$($dirty.Count) uncommitted change(s) — a task ended without committing")
    }

    # Commits the phase produced, measured from the base recorded when the run started, or
    # from the fork point if that file is gone.
    $baseFile = Join-Path $Config.logDir ("phase-{0}.base" -f ($Phase -replace '[^\w.-]', '_'))
    $base = if (Test-Path $baseFile) { (Get-Content -LiteralPath $baseFile -TotalCount 1).Trim() }
            else { (git -C $Config.codeDir merge-base (Get-MainBranch -Config $Config) $branch).Trim() }

    $commits = @(git -C $Config.codeDir log --oneline "$base..$branch")

    # No commits on the branch is usually a phase that produced nothing. It is not, when
    # the plan lives in its own repository and the task was entirely a notes task: the
    # work is real, it is just not in the code repository. Look there before calling it a
    # failure, using the second line of the .base file — the notes HEAD as it was when the
    # run started. Without that line (a run from before this existed) the old reading
    # stands, because an unmeasurable claim is not evidence.
    $notesCommits = @()
    if ($commits.Count -eq 0) {
        $notes = Get-NotesRepo -Config $Config
        $notesBase = if (Test-Path $baseFile) { @(Get-Content -LiteralPath $baseFile)[1] }
        if ($notes -and $notesBase) {
            $notesCommits = @(git -C $notes log --oneline "$($notesBase.Trim())..HEAD" 2>$null)
        }
        if ($notesCommits.Count -eq 0 -and -not $AllowNoCommits) { $problems.Add('the branch has no commits on it') }
    }

    # Every task belonging to this phase must be ticked. An unticked task with work behind
    # it is the same disagreement as a ticked task with none — both mean the ledger is not
    # describing the repository.
    $unticked = @()
    if (Test-Path $Config.plan) {
        $escaped = [regex]::Escape($Phase)
        foreach ($line in Get-Content -LiteralPath $Config.plan) {
            if ($line -match "^\s*- \[( |x)\]\s+$escaped(?:\.|\s|$)") {
                if ($Matches[1] -ne 'x') { $unticked += ($line -replace '^\s*- \[ \]\s*', '') }
            }
        }
    }
    if ($unticked.Count -gt 0) {
        $problems.Add("$($unticked.Count) task(s) in this phase not ticked: " + ($unticked -join '; '))
    }

    return [pscustomobject]@{
        ok           = ($problems.Count -eq 0)
        branch       = $branch
        base         = $base
        commits      = $commits
        notesCommits = $notesCommits
        problems     = $problems
    }
}

# ---------------------------------------------------------------------------
# Gates
# ---------------------------------------------------------------------------

# What the last Invoke-Gates found, kept so a caller can say WHICH gate failed. A run that
# stops at 21:43 saying "the gates failed" and nothing more costs whoever reads it another
# full gate cycle to learn what the runner already knew, and on a project whose suite
# includes a browser run that is fifteen minutes to recover one line.
$script:LastGateFailures = @()

function Select-FailureLines {
    <#
        The lines of a gate's output that say what went wrong, rather than the last few
        lines of it.

        The tail is the wrong end of a test runner. vitest and pytest print each failure
        where it happens and the counts at the very end, so the last eight lines of a red
        run are the names of tests that passed and a "1 failed | 457 passed" - while the
        one that failed is a hundred lines further up. That is what reached
        auto-stopped.txt: a stop note whose entire content was a number the reader already
        had, for a failure nobody could name without running the suite again.

        So find the lines carrying a failure marker, keep a little of what follows each
        one, and keep the tail as well, because the counts are still worth having.
    #>
    param(
        [string[]] $Output,
        [int] $Tail = 8,
        [int] $Before = 1,
        [int] $After = 6,
        [int] $Max = 40
    )

    $lines = @($Output | Where-Object { $null -ne $_ } | ForEach-Object { [string] $_ })
    if ($lines.Count -eq 0) { return '' }

    # Colour codes sit in front of every anchor below, and a stop note that has to be read
    # through escape sequences is barely better than no stop note at all.
    $esc = [char] 27
    $plain = @($lines | ForEach-Object { $_ -replace "$esc\[[0-9;?]*[A-Za-z]", '' })

    # Deliberately the vocabulary of the runners this is pointed at, rather than a guess at
    # what failure looks like in general: vitest and pytest (FAIL/FAILED, the numbered
    # list, the E-prefixed assertion line), tsc (error TSxxxx), pyright (- error:), ruff
    # (Found n errors), and the two usual shapes of an unhandled exception. Anything
    # unrecognised falls through to the tail, which is where it was already going.
    $marker = '(?i)' + (@(
        '^\s*(FAIL|FAILED)\b'
        '^\s*[0-9]+\)\s'
        '^\s*E\s{2,}'
        '^\s*(x|\u00d7)\s+\S'
        'AssertionError'
        '^\s*Error:'
        '\berror\s+TS[0-9]+'
        '-\s+error:'
        '^\s*Found [0-9]+ error'
        'Traceback \(most recent call last\)'
        '^\s*(-\s+Expected|\+\s+Received)'
        '^\s*Unhandled [Ee]rror'
    ) -join '|')

    $hits = @(0..($plain.Count - 1) | Where-Object { $plain[$_] -match $marker })
    if ($hits.Count -eq 0) { return (($plain | Select-Object -Last $Tail) -join "`n") }

    $keep = [System.Collections.Generic.SortedSet[int]]::new()
    foreach ($i in $hits) {
        foreach ($j in ([Math]::Max(0, $i - $Before))..([Math]::Min($plain.Count - 1, $i + $After))) {
            [void] $keep.Add($j)
        }
    }
    foreach ($j in ([Math]::Max(0, $plain.Count - $Tail))..($plain.Count - 1)) { [void] $keep.Add($j) }

    $out = [System.Collections.Generic.List[string]]::new()
    $prev = -1
    foreach ($i in $keep) {
        if ($out.Count -ge $Max) { $out.Add('  ... (more above)'); break }
        # Say where the cut is. Two blocks of output run together read as one, and a stack
        # trace that is not really under the assertion above it sends the reader nowhere.
        if ($prev -ge 0 -and $i -gt $prev + 1) { $out.Add('  ...') }
        $out.Add($plain[$i])
        $prev = $i
    }
    return ($out -join "`n")
}

# ---------------------------------------------------------------------------
# Gates by path
# ---------------------------------------------------------------------------
# A gate may list "paths": globs relative to the repository root. On a task branch, a gate
# whose paths no changed file falls under is skipped. Measured on this project's own
# sequence: a merge whose change touched no pwsh file ran its gates in about 8 minutes
# instead of 19, because the suites that only test what it did not touch stayed put.

function Get-GatePaths {
    <#
        The globs a gate's "paths" lists, as strings. None means the gate always runs.
    #>
    param($Gate)
    if (-not ($Gate -and $Gate.PSObject.Properties['paths'] -and $Gate.paths)) { return @() }
    return @(@($Gate.paths) | Where-Object { $null -ne $_ -and "$_".Trim() } | ForEach-Object { "$_" })
}

function ConvertTo-GatePathRegex {
    <#
        One glob of a gate's "paths" as a regular expression over a path relative to the
        repository root, written with forward slashes. `**` crosses folders (`**/` also matches
        no folder at all), `*` and `?` stay inside one, a trailing slash means the folder and
        everything under it, and every other character is itself. A backslash is read as a
        slash and a leading `./` or `/` is dropped. '' for a glob that names nothing.
    #>
    param([string] $Glob)
    $g = ("$Glob" -replace '\\', '/').Trim()
    $g = $g -replace '^(\./|/)+', ''
    if (-not $g) { return '' }
    if ($g.EndsWith('/')) { $g += '**' }
    $sb = [System.Text.StringBuilder]::new('^')
    $i = 0
    while ($i -lt $g.Length) {
        $c = [string] $g[$i]
        $next = if ($i + 1 -lt $g.Length) { [string] $g[$i + 1] } else { '' }
        $after = if ($i + 2 -lt $g.Length) { [string] $g[$i + 2] } else { '' }
        if ($c -eq '*' -and $next -eq '*') {
            if ($after -eq '/') { [void] $sb.Append('(?:.*/)?'); $i += 3 }
            else { [void] $sb.Append('.*'); $i += 2 }
        }
        elseif ($c -eq '*') { [void] $sb.Append('[^/]*'); $i++ }
        elseif ($c -eq '?') { [void] $sb.Append('[^/]'); $i++ }
        else { [void] $sb.Append([regex]::Escape($c)); $i++ }
    }
    [void] $sb.Append('\z')
    return $sb.ToString()
}

function Test-GatePathsChanged {
    <#
        Whether any of $Files falls under the globs in $Paths, letter case aside. The last glob
        that matches a file decides; one that starts with "!" takes the file back out, so
        "tests/" then "!tests/contract/" is everything under tests/ but that folder. With no
        glob but "!" ones, every other file counts. With no usable glob at all, the answer is
        yes: a gate whose paths name nothing runs, as one with no paths does.
    #>
    param([string[]] $Paths, [string[]] $Files)
    $rules = @(foreach ($p in @($Paths)) {
            $text = "$p".Trim()
            $exclude = $text.StartsWith('!')
            if ($exclude) { $text = $text.Substring(1) }
            $rx = ConvertTo-GatePathRegex -Glob $text
            if ($rx) { [pscustomobject]@{ exclude = $exclude; regex = $rx } }
        })
    if ($rules.Count -eq 0) { return $true }
    $default = (@($rules | Where-Object { -not $_.exclude }).Count -eq 0)
    foreach ($f in @($Files)) {
        if (-not $f) { continue }
        $path = "$f" -replace '\\', '/'
        $in = $default
        foreach ($r in $rules) { if ($path -match $r.regex) { $in = -not $r.exclude } }
        if ($in) { return $true }
    }
    return $false
}

function Get-GateChanges {
    <#
        The files this task branch changed since it left the main branch, relative to the
        repository root: committed, staged, unstaged and untracked, a renamed file under both
        its names. $null means "run every gate": with PHASEKIT_FULL_GATES=1, on the main
        branch or a detached HEAD, and whenever git cannot name the files. An empty list is
        an answer of its own: nothing changed.
    #>
    param([Parameter(Mandatory)] $Config)
    if ($env:PHASEKIT_FULL_GATES -eq '1') { return $null }
    $repo = $Config.codeDir
    # git writes file names in UTF-8; read with the console's code page, an accented folder
    # name would match no glob.
    $prior = $null
    try {
        $prior = [Console]::OutputEncoding
        [Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
    }
    catch { $prior = $null }
    try {
        # The branch first: outside a repository that is the quiet way to find out.
        $branch = ([string] (git -C $repo rev-parse --abbrev-ref HEAD 2>$null)).Trim()
        if ($LASTEXITCODE -ne 0 -or -not $branch -or $branch -eq 'HEAD') { return $null }
        $main = Get-MainBranch -Config $Config
        if ($branch -eq $main) { return $null }
        $base = ([string] (git -C $repo merge-base $main HEAD 2>$null)).Trim()
        if ($LASTEXITCODE -ne 0 -or -not $base) { return $null }
        # --no-renames: a file moved out of a gate's paths changed them as much as one moved in.
        $tracked = @(git -C $repo diff --name-only --no-renames -z $base 2>$null) -join "`n"
        if ($LASTEXITCODE -ne 0) { return $null }
        $untracked = @(git -C $repo ls-files --others --exclude-standard --full-name -z 2>$null) -join "`n"
        if ($LASTEXITCODE -ne 0) { return $null }
        # The comma keeps an empty list a list: "nothing changed" is not "run everything".
        return , @(("$tracked`0$untracked" -split "`0") | Where-Object { $_ })
    }
    catch { return $null }
    finally {
        if ($prior) { try { [Console]::OutputEncoding = $prior } catch { } }
    }
}

function Invoke-Gates {
    <#
        Runs the project's gates without an agent, so a human can check the state of the
        tree for free instead of spending a turn asking.

        Returns the number that failed. The names, exit codes and last output lines are
        left in $script:LastGateFailures for a caller that has to explain itself later.

        -Gates runs that subset instead of the whole list (fast verify mode, Get-GatePlan).

        -ByPath skips a gate with "paths" when the task branch changed nothing under them
        (Get-GateChanges, Test-GatePathsChanged), and says so on the gate's line. A skipped
        gate is not a failure: the change could not reach it.
    #>
    param([Parameter(Mandatory)] $Config, [object[]] $Gates, [switch] $ByPath)

    $script:LastGateFailures = @()

    $list = if ($null -ne $Gates) { @($Gates | Where-Object { $_ }) } else { @($Config.gates | Where-Object { $_ }) }
    if ($list.Count -eq 0) {
        $none = if ($null -ne $Gates) { 'No gates to run for this target.' } else { 'No gates defined in phasekit.json.' }
        Write-Host $none -ForegroundColor Yellow
        return 0
    }

    $failed = 0
    Write-AutoProgress "gates: $($list.Count) to run"

    # Every one of these gates is a test runner, and every test runner writes UTF-8. What
    # PowerShell decodes it with is the console's code page, which on a Windows machine is
    # cp1252 or cp850 - so a tick becomes three letters and an em dash becomes two. That
    # noise is survivable on screen, where it is next to the thing it describes, and is not
    # in a stop note read at seven the next morning, which is all that is left of the run.
    $priorEncoding = $null
    try {
        $priorEncoding = [Console]::OutputEncoding
        [Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
    }
    catch {
        # A detached run has no console to set. Nothing here is worth failing a gate over.
        $priorEncoding = $null
    }

    # Asked once, and only when a gate has paths: a project without them never calls git here.
    $changes = $null
    $asked = $false

    try {

    foreach ($g in $list) {
        $paths = @(Get-GatePaths -Gate $g)
        if ($ByPath -and $paths.Count -gt 0) {
            if (-not $asked) { $changes = Get-GateChanges -Config $Config; $asked = $true }
            if ($null -ne $changes -and -not (Test-GatePathsChanged -Paths $paths -Files $changes)) {
                Write-Host ("  SKIP  {0,-22} (nothing changed under its paths)" -f $g.name) -ForegroundColor Yellow
                Write-AutoProgress "  SKIP  $($g.name) (nothing changed under its paths)"
                continue
            }
        }

        $cwd = if ($g.cwd) { Join-Path $Config.configDir $g.cwd } else { $Config.workingDir }
        if (-not (Test-Path $cwd)) {
            Write-Host ("  FAIL  {0,-22} directory not found: {1}" -f $g.name, $cwd) -ForegroundColor Red
            $failed++
            $script:LastGateFailures += [pscustomobject]@{ name = $g.name; code = -1; tail = "directory not found: $cwd" }
            continue
        }

        # Opt-in, and off unless a gate asks for it: a failing test is not worth retrying
        # blindly, and a gate that quietly runs twice turns a real regression into a
        # coin toss. It exists for the one kind of gate whose failures are not all the
        # code's own - a browser suite drives real servers on real ports, and a run that
        # collided with the previous one's teardown reports the product as broken. That
        # answer stops an unattended sequence for as long as nobody is watching, which
        # for a weekend is three days of nothing. So the gate that knows it can be
        # disturbed says so, and every retry is printed: a gate that only passes on the
        # second attempt is a defect report, not a green tick.
        $attempts = 1
        if ($g.PSObject.Properties['retries'] -and $g.retries -gt 0) { $attempts += [int] $g.retries }

        for ($attempt = 1; $attempt -le $attempts; $attempt++) {
            Push-Location $cwd
            try {
                # Reset first: a gate that is a cmdlet rather than an executable leaves
                # $LASTEXITCODE untouched, so a stale value from an earlier command would be
                # read as this gate's result.
                $global:LASTEXITCODE = 0
                $out = Invoke-Expression $g.run 2>&1
                $ok = $?
                $code = if ($null -ne $LASTEXITCODE) { $LASTEXITCODE } elseif ($ok) { 0 } else { 1 }
            } catch {
                $out = $_.Exception.Message
                $code = 1
            } finally {
                Pop-Location
            }

            if ($code -eq 0) { break }
            if ($attempt -lt $attempts) {
                Write-Host ("  FLAKY {0,-22} exit {1} on attempt {2} of {3} - running it again" -f $g.name, $code, $attempt, $attempts) -ForegroundColor Yellow
                Write-AutoProgress "  FLAKY $($g.name) (exit $code on attempt $attempt of $attempts)"
                $lastLines = Select-FailureLines -Output $out
                if ($lastLines.Trim()) { Write-Host $lastLines -ForegroundColor DarkGray }
            }
        }

        if ($code -eq 0) {
            $note = if ($attempt -gt 1) { "  (passed on attempt $attempt of $attempts)" } else { '' }
            Write-Host ("  PASS  {0,-22} {1}{2}" -f $g.name, $g.run, $note) -ForegroundColor Green
            Write-AutoProgress "  PASS  $($g.name)$note"
        } else {
            $failed++
            Write-AutoProgress "  FAIL  $($g.name) (exit $code)"
            Write-Host ("  FAIL  {0,-22} {1}  (exit {2})" -f $g.name, $g.run, $code) -ForegroundColor Red
            $lastLines = Select-FailureLines -Output $out
            if ($lastLines.Trim()) { Write-Host $lastLines -ForegroundColor DarkGray }
            $script:LastGateFailures += [pscustomobject]@{ name = $g.name; code = $code; tail = $lastLines }
        }
    }

    }
    finally {
        if ($priorEncoding) { try { [Console]::OutputEncoding = $priorEncoding } catch { } }
    }
    return $failed
}

function Get-LastGateFailures {
    <#
        The failures the last Invoke-Gates found, in the order they were run.
    #>
    return $script:LastGateFailures
}

function Format-GateFailures {
    <#
        The failing gates as one line, for a stop note somebody reads hours later without
        the terminal that produced it.
    #>
    param($Failures)

    # Where-Object, not just @(): an empty array arrives at a parameter as $null, and
    # @($null) is a one-element array holding nothing - which reads as "1 gate failing"
    # with no name after it. The stop note is read when nobody is watching; it cannot
    # invent a failure.
    $f = @($Failures | Where-Object { $_ })
    if ($f.Count -eq 0) { return 'the merge preconditions failed on the branch' }
    $named = ($f | ForEach-Object { "$($_.name) (exit $($_.code))" }) -join ', '
    return "$($f.Count) gate(s) failing on the branch: $named"
}

# ---------------------------------------------------------------------------
# Unattended sequences
# ---------------------------------------------------------------------------

function Open-AutoJournal {
    <#
        Start the journal a sequence writes its own progress into.

        Everything an unattended run does between two phases - the gates, the merge, the
        push - happens without the agent, so none of it reaches a phase log. For the
        twenty minutes a full gate list takes, `phasekit logs -Follow` therefore has
        nothing to follow but the log of the phase that already ended, which stopped
        growing before the gates began. There was no way to tell a run doing the slowest
        part of its work from one that had quietly died.

        Truncated at the start of each sequence: the journal answers what is happening
        now, and a reader scrolling past last week's merges to find that out is back where
        they started.
    #>
    param([Parameter(Mandatory)] $Config)
    $script:AutoJournal = Join-Path $Config.logDir 'auto-progress.log'
    try {
        # On a project's first sequence the log directory does not exist yet, and without
        # this the journal was silently switched off for that whole run.
        New-Item -ItemType Directory -Path $Config.logDir -Force | Out-Null
        Set-Content -LiteralPath $script:AutoJournal `
            -Value ("{0}  sequence started" -f (Get-Date -Format 'HH:mm:ss'))
    }
    catch { $script:AutoJournal = $null }
}

function Close-AutoJournal {
    $script:AutoJournal = $null
}

function Get-AutoJournalFile {
    param([Parameter(Mandatory)] $Config)
    return (Join-Path $Config.logDir 'auto-progress.log')
}

function Write-AutoProgress {
    <#
        One line into that journal. Silent unless a sequence has opened one, which is what
        keeps a hand-run `phasekit gates` from writing into the record of a run that is not
        happening.
    #>
    param([Parameter(Mandatory)] [AllowEmptyString()] [string] $Message)
    if (-not $script:AutoJournal) { return }
    try {
        Add-Content -LiteralPath $script:AutoJournal `
            -Value ("{0}  {1}" -f (Get-Date -Format 'HH:mm:ss'), $Message)
    }
    catch {
        # The journal is a convenience for whoever is watching. A locked file must not be
        # able to stop the sequence it is describing.
    }
}

function Get-EntryTier {
    # An autoSequence entry's "tier", checked: a typo must fail at load, not pick a default.
    param($Entry)
    if (-not ($Entry -and $Entry.PSObject.Properties['tier'] -and $Entry.tier)) { return $null }
    $t = ([string] $Entry.tier).Trim().ToLowerInvariant()
    if ($t -notin @('mechanical', 'standard', 'hard')) {
        throw "autoSequence entry $($Entry.target) has tier '$($Entry.tier)'. The tiers are mechanical, standard and hard."
    }
    return $t
}

function ConvertTo-OptionalBool {
    # A per-target switch that is absent means "use the global setting", which is not the
    # same as false. $null carries that difference.
    param($Object, [string] $Name)
    if ($Object -and $Object.PSObject.Properties[$Name] -and $null -ne $Object.$Name) { return [bool] $Object.$Name }
    return $null
}

# ---------------------------------------------------------------------------
# Independent review and fix rounds
# ---------------------------------------------------------------------------
#
# Two ideas taken from harnesses that do them well (claude-autopilot, harnessd), both off
# until the person turns them on:
#   - an independent reviewer: a second session that did not do the work, cannot change
#     anything, and whose only job is to show the work is wrong. The agent that wrote the
#     code is the worst-placed to see what it missed, and the gates only catch what a test
#     was written for;
#   - fix rounds: a rejected target - by the gates or by the reviewer - is told why, in its
#     own conversation, and tries again, optionally on a stronger model, before anybody is
#     woken up. The rounds are bounded; when they run out the stop is the old one.

function Test-ReviewWanted {
    param([Parameter(Mandatory)] $Config, $Item)
    if ($Item -and $null -ne $Item.review) { return [bool] $Item.review }
    return [bool] $Config.review
}

function Get-FixRounds {
    <#
        The rounds a rejected target gets, in order: each with the model and effort it runs
        on, or $null for the target's own.
    #>
    param([Parameter(Mandatory)] $Config)
    return @(@($Config.fixRounds) | Where-Object { $_ } | ForEach-Object {
            $r = ([string] $_).Trim()
            if ($r -eq 'same') { [pscustomobject]@{ model = $null; effort = $null; label = 'same model' } }
            else {
                $m, $e = $r -split '/', 2
                [pscustomobject]@{ model = $m; effort = $(if ($e) { $e } else { $null }); label = $r }
            }
        })
}

# How much of the diff an Antigravity reviewer's prompt carries. The rest is summarised by
# git diff --stat, with the read-only git commands that read it. Measured on task 2.1: the
# whole 40,000-character diff, with the task, made a prompt too long to start agy at all.
$script:ReviewDiffMaxChars = 20000

function Get-ReviewPrompt {
    param(
        [Parameter(Mandatory)] $Config,
        [Parameter(Mandatory)] [string] $Target,
        [Parameter(Mandatory)] [string] $Base,
        [Parameter(Mandatory)] [string] $Branch,
        $Previous,
        # The diff itself, for an Antigravity reviewer: its read-only run allows only a few
        # git commands, and every command it does not need to run is one it cannot get wrong.
        [string] $Diff,
        # git diff --stat of the same range: what the reviewer is told about the part of a
        # long diff that is cut off.
        [string] $DiffStat
    )
    $section = ''
    try { $section = Get-PlanSectionText -Config $Config -Phase $Target } catch { }
    $task = if ($section) { "--- the task, quoted from $(Split-Path -Leaf $Config.plan) ---`n$section`n--- end of the task ---" }
            else { "The task is $Target in $($Config.plan); read it there." }
    $gates = (@($Config.gates | Where-Object { $_ } | ForEach-Object { $_.name })) -join ', '
    $again = ''
    if ($Previous) {
        $again = ("`nA previous review of this target raised these findings:`n$($Previous.findings)`n" +
                  "The agent that did the work then answered:`n$($Previous.answer)`n" +
                  "Judge the answers. Accept one that shows evidence (a file and line, a test, a quoted " +
                  "requirement). Raise a finding again only if its answer does not resolve it.`n")
    }
    $start = "Start with:`n  git diff $Base..$Branch --stat`n  git diff $Base..$Branch`n  git log --format=%B $Base..$Branch"
    if ($Diff) {
        $d = $Diff
        $max = $script:ReviewDiffMaxChars
        if ($Diff.Length -gt $max) {
            # Cut at a line end, so no line of the diff reaches the reviewer half-read.
            $cut = $Diff.LastIndexOf("`n", $max)
            if ($cut -le 0) { $cut = $max }
            $stat = if ($DiffStat) { $DiffStat.TrimEnd() } else { "(run git diff $Base..$Branch --stat for it)" }
            $d = ($Diff.Substring(0, $cut) +
                  "`n[... the diff is $($Diff.Length) characters and stops here, after $cut. Every file it changes " +
                  "(git diff $Base..$Branch --stat):`n$stat`n" +
                  "Read the rest of it one file at a time with git diff $Base..$Branch -- <path>, or git show " +
                  "$($Branch):<path> for a whole file, or with your file-viewing tools.]")
        }
        $start = ("Here it is (git diff $Base..$Branch); read any file in full where you need more." +
                  "`n--- diff ---`n$d`n--- end of diff ---")
    }
    # An Antigravity reviewer is refused any command outside its allow rule, and a refusal
    # ends its run with no verdict: it is told the rule up front.
    if ((Get-AgentBackend $Config.reviewModel) -eq 'agy') { $start += "`n`n$(Get-AgyReadOnlyNote)" }
    return @"
You are an independent reviewer of $Target, unattended, in a headless session. Another agent
did this work. You did not, and you cannot change anything: your tools read files and run
read-only git commands, and nothing else.

Paths: the plan is $($Config.plan); the code repository is $($Config.codeDir).
The work is the commits on $Branch since $Base. $start

$task

Your only job is to find reasons this work is wrong or incomplete. phasekit runs the gates
itself ($gates); do not try to run them. Look for:
- a requirement of the task that is not met, or only appears to be;
- behaviour that contradicts the plan or the project's own rules;
- tests that do not test what they claim, were weakened or skipped, or assert the
  implementation instead of the behaviour;
- a regression in code the task touched;
- a report, ledger or commit message that claims more than the commit contains.

Report only what you can point at, a file and line with the reason, and what you are
confident is a defect. Not style, not preferences, not work outside this task's scope. If
nothing meets that bar the verdict is PASS: a finding invented to look thorough costs a
round of work and teaches nothing.
$again
End your final message with a line that reads exactly VERDICT: PASS or VERDICT: FAIL. After
FAIL, list the findings, numbered, one per line: file:line - what is wrong - what shows it.
"@
}

function Get-ArbiterPrompt {
    <#
        What the arbiter is asked when a target stops with a question. The line it may not
        cross is the one the owner draws for any delegate: technical answers yes, product
        choices no, and never a lower bar to get a task through - the agent that stopped
        has every incentive to be told yes, so the arbiter is told what yes may not cost.
    #>
    param(
        [Parameter(Mandatory)] $Config,
        [Parameter(Mandatory)] [string] $Target,
        [string] $Problems,
        [string] $Question
    )
    $section = ''
    try { $section = Get-PlanSectionText -Config $Config -Phase $Target } catch { }
    $task = if ($section) { "--- the task, quoted from $(Split-Path -Leaf $Config.plan) ---`n$section`n--- end of the task ---" }
            else { "The task is $Target in $($Config.plan); read it there." }
    $q = if ($Question) { $Question } else { '(the agent wrote nothing; read its branch and its log to see where it stopped)' }
    if ($q.Length -gt 12000) { $q = '[...] ' + $q.Substring($q.Length - 12000) }
    # An Antigravity arbiter is refused any command outside its allow rule, and a refusal
    # ends its run with no decision: it is told the rule up front.
    $agyNote = if ((Get-AgentBackend $Config.arbiterModel) -eq 'agy') { "`n$(Get-AgyReadOnlyNote)" } else { '' }
    return @"
You are the ARBITER for an unattended build that phasekit runs one task at a time. The agent
working on $Target stopped and is waiting for an answer. The owner of the project has handed
you the questions whose answer is technical; product choices stay with the owner. You cannot
change anything: your tools read files and run read-only git commands. Read whatever you need -
the plan ($($Config.plan)), the project's rules, the code in $($Config.codeDir), the branch -
and decide.$agyNote

What phasekit saw: $Problems

--- what the agent said last ---
$q
--- end ---

$task

ANSWER IT YOURSELF only if all of these hold:
1. The answer is technical: how to build, test, measure or structure something, or which
   reading of the plan the plan itself supports.
2. It changes nothing a user of the product would see, do or be asked: no feature added,
   removed or changed, no visible text, no default, no data kept, sent or deleted.
3. It lowers no bar: no test, gate, check, security or data-safety rule is weakened, skipped
   or worked around to get the task through. A number in the plan may be adjusted only when it
   is internal (not something the plan promises users), and you say why the new one is right.
4. The plan, the task and the code give you enough to be confident.
An answer that amends the plan is allowed when it meets all four: say exactly which line
changes, and tell the agent to make that change in the plan and record it in the project's
decision log, in the same commit as the task.

OTHERWISE ESCALATE. The owner decides. When in doubt, escalate: an unnecessary question costs
the owner a minute, a wrong decision taken in their name costs the project.

End your final message in exactly one of these two forms.

DECISION: ANSWER
<the answer for the agent, in English, addressed to it: what to do and why, precise enough to
act on without asking again, ending with what to do next - finish the task, run the gates one
after the other, commit, report>

DECISION: ESCALATE
<for the owner, in plain words: what the question is, the options, which one you recommend and
why, and what is on the branch now>
"@
}

function ConvertFrom-ArbiterDecision {
    <#
        ANSWER, ESCALATE or NONE, and the text that follows, from the arbiter's last
        message. Only the last DECISION line counts: an earlier one is it quoting the format.
    #>
    param([AllowEmptyString()] [string] $Text)
    $out = [pscustomobject]@{ decision = 'NONE'; text = '' }
    if (-not $Text) { return $out }
    $lines = $Text -split "`r?`n"
    for ($i = $lines.Count - 1; $i -ge 0; $i--) {
        if ($lines[$i] -match '^\s*[*_#> ]*DECISION[*_ ]*:\s*[*_ ]*(?<d>ANSWER|ESCALATE)\b') {
            $out.decision = $Matches['d'].ToUpperInvariant()
            $out.text = if ($i -lt $lines.Count - 1) { ($lines[($i + 1)..($lines.Count - 1)] -join "`n").Trim() } else { '' }
            # An answer with nothing in it answers nothing.
            if ($out.decision -eq 'ANSWER' -and $out.text.Length -lt 20) { $out.decision = 'NONE' }
            return $out
        }
    }
    return $out
}

function Add-ArbiterDecision {
    <# One entry in decisions.md: when, which target, what was asked, what was answered. #>
    param(
        [Parameter(Mandatory)] [string] $LogDir,
        [Parameter(Mandatory)] [string] $Target,
        [string] $Question,
        [Parameter(Mandatory)] [string] $Answer,
        [string] $Model
    )
    $file = Join-Path $LogDir 'decisions.md'
    if (-not (Test-Path -LiteralPath $file)) {
        Set-Content -LiteralPath $file -Value ("# Decisions taken by the arbiter`n`nEach entry is a question an agent stopped on and the " +
            "answer phasekit's arbiter gave in the owner's place. Read them; one you disagree with is fixed with a`n" +
            "fix task, and a kind of question you want to keep answering yourself means turning the arbiter off.`n")
    }
    $q = if ($Question.Length -gt 3000) { '[...] ' + $Question.Substring($Question.Length - 3000) } else { $Question }
    $entry = @(
        ''
        "## $((Get-Date).ToString('yyyy-MM-dd HH:mm'))  $Target  ($Model)"
        ''
        '**The agent asked:**'
        ''
        ($q -split "`r?`n" | ForEach-Object { "> $_" }) -join "`n"
        ''
        '**The arbiter answered:**'
        ''
        $Answer
    ) -join "`n"
    Add-Content -LiteralPath $file -Value $entry
    return $file
}

function ConvertFrom-ReviewVerdict {
    <#
        PASS, FAIL or INCONCLUSIVE, and the findings, from the reviewer's last message.
        Only the last VERDICT line counts: an earlier one is the reviewer quoting the format.
    #>
    param([AllowEmptyString()] [string] $Text)
    $out = [pscustomobject]@{ verdict = 'INCONCLUSIVE'; findings = '' }
    if (-not $Text) { return $out }
    $lines = $Text -split "`r?`n"
    for ($i = $lines.Count - 1; $i -ge 0; $i--) {
        if ($lines[$i] -match '^\s*[*_#> ]*VERDICT[*_ ]*:\s*[*_ ]*(?<v>PASS|FAIL)\b') {
            $out.verdict = $Matches['v'].ToUpperInvariant()
            $after = if ($i -lt $lines.Count - 1) { ($lines[($i + 1)..($lines.Count - 1)] -join "`n").Trim() } else { '' }
            $before = if ($i -gt 0) { ($lines[0..($i - 1)] -join "`n").Trim() } else { '' }
            $f = if ($after) { $after } else { $before }
            if ($f.Length -gt 6000) { $f = '[...] ' + $f.Substring($f.Length - 6000) }
            if ($out.verdict -eq 'FAIL') { $out.findings = $f }
            return $out
        }
    }
    return $out
}

function Get-RejectionMessage {
    <#
        What a rejected target is told in its own conversation: why, what to do, and what
        never to do about it.
    #>
    param(
        [Parameter(Mandatory)] [string] $Target,
        [Parameter(Mandatory)] [ValidateSet('review', 'gates')] [string] $Kind,
        [AllowEmptyString()] [string] $Detail,
        [string] $Round
    )
    $intro = if ($Kind -eq 'review') {
        "An independent reviewer read your work on $Target and rejected it. Its findings:`n$Detail`n`n" +
        "For each finding: if it is a real defect, fix it. If it is not, do not change the code for " +
        "it; say in your report why, with evidence (a file and line, a test, the requirement quoted). " +
        "The reviewer will read your answer."
    } else {
        "phasekit ran the gates on your branch before merging $Target, and they failed:`n$Detail`n`n" +
        "Reproduce the failure first, then find its cause and fix it. If it is not caused by this " +
        "task, show that with evidence and fix it anyway if it is within reach; otherwise say so " +
        "and stop."
    }
    $on = if ($Round) { "`n`nThis is fix round $Round." } else { '' }
    return $intro + $on + @"


Never weaken, skip or delete a test or a gate to get through. When it is done, run the full
gates in the foreground, commit following your rules on commits (fold the fix into this
task's commit if they ask for one commit per task), and end with your usual final report.
"@
}

function Get-AutoSequence {
    <#
        The list of targets `phasekit auto` walks, read from phasekit.json:

            "autoSequence": [
              "4.2",
              { "target": "4.3", "model": "opus" },
              { "target": "4.4", "effort": "medium" },
              { "target": "6.1", "note": "needs an API key you must obtain yourself" }
            ]

        A bare string uses the configured defaults. An object may override the model or
        the effort per target, which is where the cheap-work-for-mechanical-work decision
        lives.

        The two are not the same lever, and the difference matters on a product one
        person will read end to end. A different model writes differently: on a
        mechanical task nobody minds, but across half a codebase it reads as two authors.
        The same model at lower effort thinks less about the same problem and still
        writes in one voice — so effort is the safer of the two wherever the output is
        code somebody will later copy the style of.
    #>
    param([Parameter(Mandatory)] $Config, [string[]] $Targets)

    if ($Targets) {
        # Accept both -Targets 4.2,4.3 and -Targets "4.2,4.3", since the second is what
        # survives being forwarded to a detached child process.
        $flat = @()
        foreach ($t in $Targets) { $flat += ($t -split ',' | Where-Object { $_.Trim() }) }

        # Naming a target on the command line says *which* to run, not that everything the
        # config knows about it should be forgotten. Its model, its note and its
        # allowNoCommits flag still apply.
        $configured = @{}
        foreach ($e in @($Config.autoSequence)) {
            if ($e -is [string]) { $configured[$e] = [pscustomobject]@{ target = $e; model = $null; effort = $null; note = $null; allowNoCommits = $false; checkpoint = $false; review = $null; tier = $null } }
            elseif ($e.target)   { $configured[$e.target] = [pscustomobject]@{ target = $e.target; model = $e.model; effort = $e.effort; note = $e.note; allowNoCommits = [bool]$e.allowNoCommits; checkpoint = [bool]$e.checkpoint; review = (ConvertTo-OptionalBool $e 'review'); tier = (Get-EntryTier $e) } }
        }

        return @($flat | ForEach-Object {
            $name = $_.Trim()
            if ($configured.ContainsKey($name)) { $configured[$name] }
            else { [pscustomobject]@{ target = $name; model = $null; effort = $null; note = $null; allowNoCommits = $false; checkpoint = $false; review = $null; tier = $null } }
        })
    }

    if (-not $Config.autoSequence -or $Config.autoSequence.Count -eq 0) {
        throw 'Nothing to run. Add "autoSequence" to phasekit.json, or pass -Targets 4.2,4.3'
    }

    $i = -1
    return @($Config.autoSequence | ForEach-Object {
        $i++
        if ($_ -is [string]) { [pscustomobject]@{ target = $_; model = $null; effort = $null; note = $null; allowNoCommits = $false; checkpoint = $false; review = $null; tier = $null } }
        else {
            # Say which entry is wrong and what it is missing. Without this the run
            # walks on with an empty target and dies several frames later on
            # "Cannot bind argument to parameter 'Target'", which names neither the
            # file nor the entry — a config typo reported as an internal error.
            if (-not $_.target) {
                $keys = @($_.PSObject.Properties.Name) -join ', '
                throw ("autoSequence entry $i has no `"target`". It has: $keys. " +
                       'Each entry is either a bare string ("4.2") or an object with a ' +
                       '"target" key ({ "target": "4.2", "note": "..." }).')
            }
            [pscustomobject]@{ target = $_.target; model = $_.model; effort = $_.effort; note = $_.note; allowNoCommits = [bool]$_.allowNoCommits; checkpoint = [bool]$_.checkpoint; review = (ConvertTo-OptionalBool $_ 'review'); tier = (Get-EntryTier $_) }
        }
    })
}

function New-RepoSnapshot {
    <#
        One reading of the two things that decide whether a target has landed: the plan's
        ledger, and which branches exist and are already contained in the main branch.

        Asking those questions one target at a time costs three git processes and a file
        read each, which is invisible for a sequence of five and half a minute for a
        sequence of fifty. Taken once and passed around, the same answers cost three
        processes in total.
    #>
    param([Parameter(Mandatory)] $Config)

    $main = Get-MainBranch -Config $Config

    $branches = @{}
    $tips = @{}
    foreach ($b in @(git -C $Config.codeDir for-each-ref --format='%(refname:short) %(objectname)' "refs/heads/$($Config.branchPrefix)*")) {
        if (-not $b) { continue }
        $name, $tip = ([string] $b).Trim() -split '\s+', 2
        if ($name) {
            $branches[$name] = $true
            if ($tip) { $tips[$name] = $tip.Trim() }
        }
    }
    $mainTip = ([string] (git -C $Config.codeDir rev-parse --verify --quiet $main)).Trim()

    $merged = @{}
    foreach ($b in @(git -C $Config.codeDir branch --merged $main --format='%(refname:short)')) {
        if ($b) { $merged[$b.Trim()] = $true }
    }

    # How many commits each unmerged branch is carrying. Only the unmerged ones are
    # asked — usually one or two — because that is the whole question: a branch with
    # commits that has not landed yet is work waiting on its gates, and a dashboard
    # that could not tell it apart from an abandoned one would report every merge as
    # a stall. The gates take longer than the window that decides a run is quiet.
    $ahead = @{}
    foreach ($b in $branches.Keys) {
        if ($merged.ContainsKey($b)) { continue }
        $ahead[$b] = [int] (git -C $Config.codeDir rev-list --count "$main..$b" 2>$null)
    }

    $hasPlan = Test-Path $Config.plan
    $planLines = if ($hasPlan) { @(Get-Content -LiteralPath $Config.plan) } else { @() }

    # The commits on the main branch's own line, first parents only. A branch whose tip is
    # one of them never got a commit of its own: it was cut from main and main moved on.
    # A branch that landed is never on that line, because --no-ff puts its tip behind a
    # merge commit, as a second parent.
    $mainLine = @{}
    if ($mainTip) {
        foreach ($c in @(git -C $Config.codeDir rev-list --first-parent $main 2>$null)) {
            if ($c) { $mainLine[([string] $c).Trim()] = $true }
        }
    }

    return [pscustomobject]@{
        main      = $main
        mainTip   = $mainTip
        mainLine  = $mainLine
        branches  = $branches
        tips      = $tips
        merged    = $merged
        ahead     = $ahead
        hasPlan   = $hasPlan
        planLines = $planLines
    }
}

function Test-TargetDone {
    <#
        Whether a target has already landed, so a rerun of the sequence picks up where it
        stopped instead of redoing finished work. Done means both halves agree: every
        ledger box for it is ticked, AND its branch is either gone or already contained in
        the main branch. One without the other is the ledger-versus-repository
        disagreement this whole tool exists to surface, so it counts as not done.
    #>
    param(
        [Parameter(Mandatory)] $Config,
        [Parameter(Mandatory)] [string] $Target,
        # A reading of the repository and the plan taken once by the caller. Left out, one
        # is taken for this call alone — so every existing caller keeps working and there
        # is still only one set of rules for what "done" means.
        $Snapshot,
        # A target that legitimately produces no commit ends with its branch still
        # pointing at the main branch, which is the one case where that is not evidence
        # of anything having gone wrong.
        [switch] $AllowNoCommits
    )

    if (-not $Snapshot) { $Snapshot = New-RepoSnapshot -Config $Config }

    $escaped = [regex]::Escape($Target)
    $boxes = @()
    $hasPlan = $Snapshot.hasPlan
    foreach ($line in $Snapshot.planLines) {
        # "4.2" matches its own box; a phase like "4" matches every 4.x box.
        if ($line -match "^\s*- \[( |x)\]\s+$escaped(\.|\s)") { $boxes += $Matches[1] }
    }

    # No plan file at all is not the same as an unticked box. A plan is deleted once it is
    # finished — that is the last task in this very workflow — and reading its absence as
    # "nothing has been done" would have `auto` redo the entire refactor from the first
    # target. With no ledger there is no ledger-versus-repository disagreement to catch,
    # so the repository alone decides.
    if ($hasPlan) {
        if ($boxes.Count -eq 0) { return $false }
        if ($boxes -contains ' ') { return $false }
    }

    $branch = "$($Config.branchPrefix)$Target"
    if (-not $Snapshot.branches.ContainsKey($branch)) {
        # With a ledger, a missing branch means merged and tidied away — the tick is the
        # evidence and the branch was only ever a working area. With no ledger there is no
        # evidence at all, and a target that was never started looks exactly the same. So
        # the two cases part here: no plan, no branch, not done. Redoing finished work
        # wastes a session; skipping unfinished work builds everything after it on sand.
        return $hasPlan
    }

    # A branch that exists and points exactly where the main branch does was created and
    # never committed to. `git branch --merged` calls it contained, because containing
    # nothing is trivially true - so a ticked ledger over an empty branch read as "landed
    # and merged", and the sequence walked past a task whose work was still only on disk.
    # That is the ledger-versus-repository disagreement this function exists to catch, and
    # it was the one shape of it that got through.
    #
    # The tip is what separates the two cases, and only because merges here are --no-ff:
    # a branch that really landed has the merge commit sitting on top of it, so it can
    # never share the main branch's tip. The check is skipped for a target declared to
    # produce no commits, where an empty branch is the expected ending.
    if (-not $AllowNoCommits -and $Snapshot.mainTip -and $Snapshot.tips -and
        $Snapshot.tips.ContainsKey($branch) -and $Snapshot.tips[$branch] -eq $Snapshot.mainTip) {
        return $false
    }

    # The same empty branch after main has moved on. A commit made on main between the
    # cut and the check, for example an edit while the run was paused, leaves the empty
    # branch behind main's tip instead of on it. The tip check above then lets it through,
    # and a target whose ledger was ticked on disk but never committed is walked past.
    # Its tip is still on main's own line, and nothing that landed through a merge is.
    if (-not $AllowNoCommits -and $Snapshot.mainLine -and $Snapshot.tips -and
        $Snapshot.tips.ContainsKey($branch) -and $Snapshot.mainLine.ContainsKey($Snapshot.tips[$branch])) {
        return $false
    }

    return $Snapshot.merged.ContainsKey($branch)
}

function Test-DeadSession {
    <#
        The resume that cannot ever work: the pinned conversation is not on this machine
        any more. claude says so and exits in under a second.

        It earns its own answer because both of the general remedies make it worse.
        Retrying resumes the same missing id and fails identically, and the pin stays on
        disk to take every later reply and continue down the same hole. Whatever the lost
        session managed to do is on the branch, and the branch is what the run should be
        judging instead.
    #>
    param([Parameter(Mandatory)] [AllowEmptyString()] [string] $LogTail)
    return ($LogTail -match '(?i)No conversation found with session ID')
}

function Test-TransientFailure {
    <#
        Whether a non-zero exit was the network rather than the work. A dropped stream or a
        5xx is worth retrying blindly; an agent that stopped to ask a question is not, and
        retrying that one just burns turns re-asking it.
    #>
    param([Parameter(Mandatory)] [string] $LogTail)
    # A gateway status is a number on its own, never the digits inside a session id.
    return ($LogTail -match '(?i)api error|stalled mid-stream|connection (reset|closed|error)|ECONNRESET|ETIMEDOUT|socket hang up|(?<![\w.+-])50[234](?![\w.:+-])|overloaded')
}

# ---------------------------------------------------------------------------
# How far along, and how much longer
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# Is a runner actually running
# ---------------------------------------------------------------------------

<#
    An unattended sequence has exactly one failure it cannot report: being killed. A run
    that stops writes auto-stopped.txt, sounds the notice and says why. A run that is
    killed - the terminal that launched it closes, the machine is logged out, the process
    tree it happened to be parented to goes away - writes nothing at all, because nothing
    ran to write it. It cost three hours on 2026-09-02: the sequence was waiting out a
    usage limit, the launcher died, and the only reason anybody found out was a dashboard
    reporting the target as quiet.

    So the runner leaves a mark saying which process it is, and anything that reports on
    the sequence can ask that process whether it is alive. Two facts are recorded, not
    one: the pid, and the moment that pid started. Windows hands pids out again, and a
    stale mark whose number now belongs to a browser would report a dead sequence as
    healthy - which is the exact lie this exists to prevent.
#>

function Get-RunnerFile {
    param([Parameter(Mandatory)] $Config)
    return (Join-Path $Config.logDir 'auto-running.json')
}

function Set-RunnerMark {
    <#
        Records this process as the runner, and which target it is on. Called again at
        every target, so a mark left behind by a killed run names the target it died on.
    #>
    param(
        [Parameter(Mandatory)] $Config,
        [string] $Target
    )

    $me = Get-Process -Id $PID
    $mark = [ordered]@{
        pid       = $PID
        # ISO 8601 round-trip: parsed back by the reader, and readable by a person who
        # opens the file to see what is holding the sequence.
        pidStart  = $me.StartTime.ToString('o')
        started   = (Get-Date).ToString('o')
        target    = $Target
        machine   = [System.Net.Dns]::GetHostName()
        config    = $Config.configPath
    }
    $dir = Split-Path -Parent (Get-RunnerFile -Config $Config)
    if (-not (Test-Path $dir)) { New-Item -ItemType Directory -Path $dir -Force | Out-Null }
    Set-Content -LiteralPath (Get-RunnerFile -Config $Config) -Value ($mark | ConvertTo-Json)
}

function Clear-RunnerMark {
    <#
        Removes the mark, but only if it is this process's. A second runner that refused
        to start must not delete the mark belonging to the one it refused to disturb.
    #>
    param([Parameter(Mandatory)] $Config)

    $state = Get-RunnerState -Config $Config
    if ($state -and $state.pid -ne $PID) { return }
    Remove-Item -LiteralPath (Get-RunnerFile -Config $Config) -ErrorAction SilentlyContinue
}

function Get-RunnerState {
    <#
        Who, if anyone, is running this sequence.

            $null    no mark - no sequence has run since the last one finished cleanly
            alive    that process is still there and still is a runner
            dead     the mark is there and the process is not: the run was killed, and
                     nothing else anywhere records that it was

        A mark from another machine is reported as such rather than guessed at: the pid
        means nothing here, and calling it dead would be a claim this machine cannot make.
    #>
    param([Parameter(Mandatory)] $Config)

    $file = Get-RunnerFile -Config $Config
    if (-not (Test-Path $file)) { return $null }

    try { $m = Get-Content -LiteralPath $file -Raw | ConvertFrom-Json } catch { return $null }
    if (-not $m.pid) { return $null }

    $here = ($m.machine -eq [System.Net.Dns]::GetHostName())
    $alive = $false
    if ($here) {
        $proc = Get-Process -Id ([int] $m.pid) -ErrorAction SilentlyContinue
        if ($proc) {
            # The pid alone is not evidence. A recycled pid belonging to something else
            # would report a killed sequence as healthy, so the start time must match too.
            try { $alive = ([datetime] $m.pidStart - $proc.StartTime).Duration().TotalSeconds -lt 2 }
            catch { $alive = $true }
        }
    }

    $started = $null
    try { $started = [datetime] $m.started } catch { }

    return [pscustomobject]@{
        pid     = [int] $m.pid
        target  = [string] $m.target
        started = $started
        machine = [string] $m.machine
        here    = $here
        alive   = $alive
    }
}

# ---------------------------------------------------------------------------
# Pausing
# ---------------------------------------------------------------------------
#
# A laptop that goes into a bag mid-target had two bad options: leave the run going and
# hope the standby is survived, or kill it by hand and then remember that the logon task
# will start it again at the next logon. A pause is the third. The whole process tree stops
# now, a marker that every automatic start honours is left behind, and a resume carries on
# the same target in the same conversation. Nothing a pause throws away was progress: the
# branch, the files on disk and the transcript all stay, which is exactly what a resume
# after a power cut already relies on.

function Get-PauseFile {
    param([Parameter(Mandatory)] $Config)
    return (Join-Path $Config.logDir 'auto-paused.json')
}

function Get-PauseState {
    <#
        $null when the sequence is not paused. Otherwise when it was paused, on which
        target, and the command line of the runner it stopped, so a resume can start that
        same runner again.

        A marker that cannot be read still means paused: a half-written file must not be
        what lets the logon task start a run somebody asked to hold.
    #>
    param([Parameter(Mandatory)] $Config)

    $file = Get-PauseFile -Config $Config
    if (-not (Test-Path $file)) { return $null }

    try { $p = Get-Content -LiteralPath $file -Raw | ConvertFrom-Json } catch { $p = $null }
    $since = $null
    if ($p) { try { $since = [datetime] $p.since } catch { } }
    return [pscustomobject]@{
        since   = $since
        target  = $(if ($p) { [string] $p.target } else { '' })
        command = $(if ($p) { [string] $p.command } else { '' })
    }
}

function Set-PauseState {
    param(
        [Parameter(Mandatory)] $Config,
        [string] $Target,
        [string] $Command
    )

    $file = Get-PauseFile -Config $Config
    $dir = Split-Path -Parent $file
    if (-not (Test-Path $dir)) { New-Item -ItemType Directory -Path $dir -Force | Out-Null }
    $state = [ordered]@{ since = (Get-Date).ToString('o'); target = $Target; command = $Command }
    Set-Content -LiteralPath $file -Value ($state | ConvertTo-Json)
}

function Get-ProcessCommandLine {
    param([Parameter(Mandatory)] [int] $Id)

    if ($IsWindows) {
        return [string] (Get-CimInstance Win32_Process -Filter "ProcessId=$Id" -ErrorAction SilentlyContinue).CommandLine
    }
    $f = "/proc/$Id/cmdline"
    if (Test-Path $f) { return ((Get-Content -LiteralPath $f -Raw) -replace "`0", ' ').Trim() }
    # macOS has no /proc: ps gives the same words, joined by spaces, unshortened (-ww). Without
    # it a pause recorded no command, and resume could not start the runner again.
    if ($IsMacOS) {
        $out = @(& ps -ww -o args= -p $Id 2>$null)
        if ($LASTEXITCODE -eq 0) { return ($out -join ' ').Trim() }
    }
    return ''
}

function Split-CommandLineArgs {
    <#
        A command line without its executable: what a relaunch hands the same
        executable. The executable is either quoted - "C:\Program Files\...\pwsh.exe" -
        or ends at the first space.
    #>
    param([Parameter(Mandatory)] [AllowEmptyString()] [string] $CommandLine)

    $s = $CommandLine.TrimStart()
    if ($s.StartsWith('"')) {
        $end = $s.IndexOf('"', 1)
        if ($end -lt 0) { return '' }
        return $s.Substring($end + 1).Trim()
    }
    $space = $s.IndexOf(' ')
    if ($space -lt 0) { return '' }
    return $s.Substring($space + 1).Trim()
}

function Get-ResumeArguments {
    <#
        What a resume hands this pwsh to start the paused runner again: the arguments of the
        command line the runner was started with (Split-CommandLineArgs). A runner the Python
        implementation started - `python -m phasekit auto ...` - cannot be handed to pwsh as
        it is: its phasekit arguments go after this script instead, the way Start-Detached
        starts a runner, so the sequence carries on in this implementation. A project can
        switch implementation while paused (invariant 4, PLAN.md 4.1). .other says so.
    #>
    param(
        [Parameter(Mandatory)] [AllowEmptyString()] [string] $CommandLine,
        [Parameter(Mandatory)] [string] $ScriptPath
    )

    $argLine = Split-CommandLineArgs -CommandLine $CommandLine
    # A pwsh runner names this script; only a command line that does not, and runs the
    # phasekit module, is the other implementation's.
    if ($argLine -match '(?i)phasekit\.ps1' -or $argLine -notmatch '(?i)(?:^|\s)-m\s+phasekit(?:\s+(?<rest>.*))?$') {
        return [pscustomobject]@{ arguments = $argLine; other = $false }
    }
    $rest = ([string] $Matches['rest']).Trim()
    $quote = { param($a) if ($a -match '\s') { '"' + $a + '"' } else { $a } }
    # -ExecutionPolicy is a Windows concept; pwsh elsewhere rejects it (Start-Detached).
    $policy = if ($IsWindows) { @('-ExecutionPolicy', 'Bypass') } else { @() }
    $own = @('-NoProfile') + $policy + @('-File', (& $quote $ScriptPath))
    if ($rest) { $own += $rest }
    return [pscustomobject]@{ arguments = ($own -join ' '); other = $true }
}

function Start-Unattached {
    <#
        Off Windows, Start-Process gives the new process this one's stdin, stdout and stderr:
        a detached runner would write into the terminal it left and hold open the pipe of
        whoever started it, until it ends. Start-Process cannot point them all at /dev/null,
        so /bin/sh does, ignores the terminal's hang-up, and execs the program in its own
        process: the pid returned is the program's. -ArgumentLine is one string, split as
        Start-Process splits it. Windows has Start-Process -WindowStyle Hidden instead.
    #>
    param(
        [Parameter(Mandatory)] [string] $FilePath,
        [AllowEmptyString()] [string] $ArgumentLine = ''
    )
    $exe = if ($FilePath -match '\s') { '"' + $FilePath + '"' } else { $FilePath }
    $line = '-c "trap '''' HUP; exec \"$@\" </dev/null >/dev/null 2>&1" phasekit ' + $exe
    if ($ArgumentLine) { $line += ' ' + $ArgumentLine }
    return Start-Process -FilePath '/bin/sh' -ArgumentList $line -PassThru -ErrorAction Stop
}

function Stop-ProcessTree {
    <#
        Stops a process and everything under it: the runner, the claude it started, the
        gates that claude started, and the test server those gates started. Stopping only
        the top leaves the rest running headless - still writing to the branch, still
        holding the port the next run needs.
    #>
    param([Parameter(Mandatory)] [int] $Id)

    if ($IsWindows) {
        # taskkill is a native command, and a process that has lost its console host cannot
        # start one with the call operator: on the main thread that throws (0xE9), but from
        # the stall guard's thread it hangs - taskkill.exe starts and never ends, so the
        # agent is never stopped and the runner waits on it (measured 2026-11-21, pwsh
        # 7.6.10 on Windows 10.0.26300). Started directly, without a window and with its
        # output redirected, it needs no console, and the wait is bounded: when it cannot
        # start or does not end, the walk below, which needs no native command, does the
        # job. 128 is "not found", which leaves nothing to do either.
        $ran = $false
        $kill = $null
        try {
            $psi = [Diagnostics.ProcessStartInfo]::new((Join-Path ([Environment]::SystemDirectory) 'taskkill.exe'))
            foreach ($a in @('/PID', "$Id", '/T', '/F')) { $psi.ArgumentList.Add($a) }
            $psi.UseShellExecute = $false
            $psi.CreateNoWindow = $true
            $psi.RedirectStandardOutput = $true
            $psi.RedirectStandardError = $true
            $kill = [Diagnostics.Process]::Start($psi)
            # Drained as it comes, so a long list of stopped processes cannot fill the pipe.
            $null = $kill.StandardOutput.ReadToEndAsync()
            $null = $kill.StandardError.ReadToEndAsync()
            if ($kill.WaitForExit(30000)) { $ran = $kill.ExitCode -in @(0, 128) }
            else { try { $kill.Kill() } catch { } }
        }
        catch { }
        finally { if ($kill) { $kill.Dispose() } }
        if ($ran) { return }
    }
    $self = Get-Process -Id $Id -ErrorAction SilentlyContinue
    if (-not $self) { return }
    $born = $null
    try { $born = $self.StartTime } catch { }
    foreach ($child in @(Get-Process -ErrorAction SilentlyContinue | Where-Object { $_.Parent -and $_.Parent.Id -eq $Id })) {
        # A child older than its parent names a parent id that has since been reused:
        # it belongs to somebody else.
        $childBorn = $null
        try { $childBorn = $child.StartTime } catch { }
        if ($born -and $childBorn -and $childBorn -lt $born) { continue }
        Stop-ProcessTree -Id $child.Id
    }
    Stop-Process -Id $Id -Force -ErrorAction SilentlyContinue
}

function Remove-StaleGitLock {
    <#
        A process stopped inside a git command leaves .git/index.lock behind, and every
        git command after it then refuses to run - the resumed target's first `git
        status` included. Removed only while no git process is running, because a live
        one owns its lock. Returns whether a lock was removed.
    #>
    param(
        [Parameter(Mandatory)] [string] $RepoDir,
        [bool] $GitRunning = [bool] (Get-Process git -ErrorAction SilentlyContinue)
    )

    $lock = Join-Path $RepoDir '.git' 'index.lock'
    if ($GitRunning -or -not (Test-Path $lock)) { return $false }
    Remove-Item -LiteralPath $lock -Force
    return $true
}

# What an agent's background command can hang from. An orphan whose root is anything
# else - an editor, a browser - is somebody's application, however it names the project.
$script:OrphanRootNames = @('bash.exe', 'sh.exe', 'cmd.exe', 'pwsh.exe', 'powershell.exe',
                            'node.exe', 'npm.exe', 'npx.exe', 'python.exe', 'py.exe', 'git.exe')

function Get-OrphanedWork {
    <#
        Process trees a runner started and no longer holds. A command sent to the
        background - a browser suite the agent left running while it read on - is
        started by a shell that then exits, and from that moment its tree hangs from a
        parent that is gone, where stopping the runner's own tree never reaches it. One
        survived a pause with the suite's two test servers still bound to their ports,
        and the next gate failed in seconds on "port already used".

        A root counts when its parent is gone (or its pid was reused by a younger
        process), it started at or after -Since, it is a shell or a command-line tool,
        and something in its tree names one of -Dirs on its command line. The last two
        conditions keep this to the project's own work: an editor opened on the project
        folder names it too, and is left alone.

        Windows only, where the process table keeps a parent id that can be gone.
        -Processes takes that table directly, for tests.
    #>
    param(
        [Parameter(Mandatory)] [datetime] $Since,
        [Parameter(Mandatory)] [string[]] $Dirs,
        [object[]] $Processes
    )

    if (-not $Processes) {
        if (-not $IsWindows) { return @() }
        $Processes = @(Get-CimInstance Win32_Process |
            Select-Object ProcessId, ParentProcessId, Name, CreationDate, CommandLine)
    }

    $byId = @{}
    $children = @{}
    foreach ($p in $Processes) {
        $byId[[int] $p.ProcessId] = $p
        $parentId = [int] $p.ParentProcessId
        if (-not $children.ContainsKey($parentId)) {
            $children[$parentId] = [System.Collections.Generic.List[object]]::new()
        }
        $children[$parentId].Add($p)
    }

    $found = foreach ($p in $Processes) {
        if (-not $p.CreationDate -or $p.CreationDate -lt $Since) { continue }
        if ($script:OrphanRootNames -notcontains ([string] $p.Name).ToLowerInvariant()) { continue }
        $parent = $byId[[int] $p.ParentProcessId]
        # A parent younger than its child is a reused pid - someone else entirely.
        if ($parent -and $parent.CreationDate -le $p.CreationDate) { continue }

        $namesProject = $false
        $pending = [System.Collections.Generic.Stack[object]]::new()
        $pending.Push($p)
        while ($pending.Count -gt 0 -and -not $namesProject) {
            $n = $pending.Pop()
            foreach ($d in $Dirs) {
                if ($d -and $n.CommandLine -and
                    $n.CommandLine.IndexOf($d, [StringComparison]::OrdinalIgnoreCase) -ge 0) { $namesProject = $true }
            }
            if ($children.ContainsKey([int] $n.ProcessId)) {
                foreach ($c in $children[[int] $n.ProcessId]) {
                    if ($c.CreationDate -ge $n.CreationDate) { $pending.Push($c) }
                }
            }
        }
        if ($namesProject) { $p }
    }
    return @($found)
}

<#
    A runner that was killed cannot restart itself, and the logon task only helps if
    somebody logs on. Over a weekend nobody does, so the machine sits with a dead
    process, an untouched sequence and no way to say either.

    The check below is what a periodic task asks. It has exactly one condition, and it
    is the mark that makes it that simple: a sequence that finished, and a sequence that
    stopped on purpose because something needs a person, both clear the mark on their way
    out. A mark still on disk whose process is gone therefore means one thing only - the
    run was killed. That is the single case worth restarting, and every other reading of
    the same directory is left alone, which is what keeps a watchdog from relaunching a
    stop that was deliberate and burning a session every quarter of an hour to do it.

    The restart history is the other half. A run that dies on startup would otherwise be
    restarted forever, and each attempt costs a real session; three deaths inside three
    hours is a fault no relaunch is going to fix, so the watchdog says so and goes quiet
    rather than spending the weekend proving it.
#>

function Get-WatchdogFile {
    param([Parameter(Mandatory)] $Config)
    return (Join-Path $Config.logDir 'auto-watchdog.json')
}

function Invoke-WatchdogCheck {
    <#
        Reads the sequence's state and decides, recording a restart when it calls for one.
        It never launches anything: the caller does that, so this can be driven through
        every branch in a test without a sequence existing.

            idle       no mark - finished, stopped on purpose, or never started
            running    the runner is alive
            elsewhere  the mark belongs to another machine, which says nothing here
            restart    the mark is here and its process is gone: relaunch it
            given-up   it has been relaunched too often, too recently, to keep trying
    #>
    param(
        [Parameter(Mandatory)] $Config,

        # Three tries in three hours. Past that the failure is not the kind a restart
        # fixes, and each further attempt costs a session nobody is watching.
        [int] $MaxRestarts = 3,
        [int] $WindowMinutes = 180,

        # Injected by the tests, which have to place a death in the past.
        [datetime] $Now = (Get-Date)
    )

    $file = Get-WatchdogFile -Config $Config
    $history = @()
    if (Test-Path $file) {
        try {
            $raw = Get-Content -LiteralPath $file -Raw | ConvertFrom-Json
            foreach ($r in @($raw.restarts)) {
                try { $history += [datetime] $r } catch { }
            }
        } catch { }
    }
    # Anything older than the window is not evidence of anything: a run that died once a
    # month ago and once today has not been failing, it has failed twice.
    $recent = @($history | Where-Object { ($Now - $_).TotalMinutes -lt $WindowMinutes })

    $verdict = { param($action, $why) [pscustomobject]@{
        action = $action; why = $why; restarts = $recent.Count; target = $null } }

    $state = Get-RunnerState -Config $Config
    if ($null -eq $state) { return (& $verdict 'idle' 'no sequence is running here') }
    if ($state.alive)     { return (& $verdict 'running' "process $($state.pid) is on $($state.target)") }
    if (-not $state.here) { return (& $verdict 'elsewhere' "the mark belongs to $($state.machine)") }

    if ($recent.Count -ge $MaxRestarts) {
        $v = & $verdict 'given-up' ("restarted $($recent.Count) times in the last $WindowMinutes minutes and it keeps dying")
        $v.target = $state.target
        return $v
    }

    $recent += $Now
    $dir = Split-Path -Parent $file
    if (-not (Test-Path $dir)) { New-Item -ItemType Directory -Path $dir -Force | Out-Null }
    Set-Content -LiteralPath $file -Value (
        [ordered]@{ restarts = @($recent | ForEach-Object { $_.ToString('o') }) } | ConvertTo-Json)

    $v = & $verdict 'restart' "process $($state.pid) was killed while on $($state.target)"
    $v.restarts = $recent.Count
    $v.target = $state.target
    return $v
}

function Test-UnfinishedWorkStop {
    <#
    .SYNOPSIS
        Did this phase stop with its work on disk and no commit behind it?

    .DESCRIPTION
        The one stop reason that is not a question. A task that ends its turn while a
        suite is still running in the background takes the suite down with it and leaves
        the branch dirty and empty, and the answer is always the same sentence typed by
        hand at whatever hour somebody notices. There is nothing in it for a person to
        decide, so it is not worth waking one up for.

        Narrow on purpose. It demands work on disk: changes waiting to be saved are what
        make "finish what you started" the right answer rather than a guess about what
        went wrong. Every other problem disqualifies it - a branch that does not exist,
        the wrong branch checked out, a ledger that disagrees with the repository - since
        each of those says something happened that nobody has understood yet.
    #>
    param([Parameter(Mandatory)] $Report)

    if ($Report.ok) { return $false }

    $dirty = $false
    $noCommits = $false
    $unticked = $false
    foreach ($problem in $Report.problems) {
        if ([string] $problem -eq 'the branch has no commits on it') { $noCommits = $true; continue }
        if (([string] $problem).Contains('uncommitted change(s)')) { $dirty = $true; continue }
        if (([string] $problem).Contains('task(s) in this phase not ticked:')) { $unticked = $true; continue }
        return $false
    }
    return ($dirty -and (-not $unticked -or $noCommits))
}

function Get-OrphanedWorkPrompt {
    <#
        The prompt for finishing work whose conversation is gone.

        Get-UnfinishedWorkAnswer speaks to the session that did the work and needs only to
        say "commit it". This one speaks to a conversation that has never seen any of it,
        so it has to hand over the whole situation: the task as the plan states it, the
        fact that a previous attempt left changes on disk, and the instruction to judge
        that work rather than trust it.

        Judge rather than trust is the important half. The earlier attempt ended without
        committing, so the one thing known about it is that it did not finish - and a
        fresh agent told to "commit what is there" would commit a half-written refactor
        as readily as a finished one.
    #>
    param(
        [Parameter(Mandatory)] $Config,
        [Parameter(Mandatory)] [string] $Target,
        # Why a session on another model takes over: a fix round on the other CLI, or a
        # spent allowance. The work so far may be committed already, so the wording differs.
        [string] $Handover
    )

    if ($Handover) {
        $main = Get-MainBranch -Config $Config
        $handoverText = @"
Another session has been working on $Target, on a different model or CLI, and its
conversation is not available to you. Its work so far is on the branch that is already
checked out: the commits since $main (``git log $main..HEAD``, ``git diff $main``) and any
uncommitted changes (``git status``). Read all of it as a reviewer, not as its author.

Why you are taking over:
$Handover

Then carry the task to the end, following its prompt below. Its CHECK FIRST step may ask
for a clean tree or no commits yet; those conditions do not apply here. Commit following
the project's rules on commits (fold your changes into this task's commit if they ask for
one commit per task), and tick the $Target row in the ledger if it is not ticked yet.

---------------------------------------------------------------------------

"@
        return $handoverText + (Build-PhasePrompt -Config $Config -Phase $Target)
    }

    $preamble = @"
An earlier attempt at $Target ended without committing, and its conversation is gone, so
you are picking up work you have not seen. The changes are still on disk, on the branch
that is already checked out.

Start there, before anything else:

1. Read the diff - ``git status`` then ``git diff`` - and read it as a reviewer, not as
   its author. It is unfinished by definition: the attempt that wrote it did not get to
   the end.
2. Compare it against the task below. Finish whatever is missing, and correct whatever is
   wrong. If some of it is wrong-headed rather than incomplete, discard that part and do
   it properly - you are not obliged to keep it.
3. Run the gates in the FOREGROUND and let each call block until it returns. Read each
   result and fix what is red.
4. Make one commit with all of it, new files included, then tick the $Target row in the
   ledger.

The task that work was meant to carry out follows. It is the ordinary prompt for it,
unchanged, which means its CHECK FIRST step asks for a clean working tree. That one
condition does not apply here and is not a reason to stop: the tree is dirty because the
work you are picking up is sitting in it. Check the rest of that step as written.

---------------------------------------------------------------------------

"@

    return $preamble + (Build-PhasePrompt -Config $Config -Phase $Target)
}

function Get-UnfinishedWorkAnswer {
    <#
    .SYNOPSIS
        What to say to a task that stopped that way, in the words its prompt already uses.
    #>
    param([Parameter(Mandatory)] [string] $Target)

    return @"
You ended your turn with the work of $Target still uncommitted, on a branch that carries
no commits. If you left anything running in the background, ending the turn ended the
process and killed it too: nothing will report back, and no notification is coming.

Nothing is lost - the changes are still on disk. Finish it now, in this turn, without
ending the turn in between:

1. Run the gates in the FOREGROUND and let each call block, however long they take. Do
   not start anything in the background, do not use a monitor, and do not say you will
   check back later. There is no later.
2. Read each result, and fix whatever is red.
3. Make one commit with all of it, new files included.
4. Tick the $Target row in the ledger.

Then stop.
"@
}

function Format-Duration {
    <#
        Minutes as something a person reads at a glance. Anything past a day is quoted in
        days, because "4103m" and "2d 20h" are the same number and only one of them
        answers "do I go to bed".
    #>
    param([AllowNull()] [System.Nullable[double]] $Minutes)

    if ($null -eq $Minutes) { return '--' }
    if ($Minutes -lt 1) { return '<1m' }

    $total = [int] [Math]::Round($Minutes)
    if ($total -lt 60) { return "${total}m" }

    $hours = [int] [Math]::Floor($total / 60)
    $mins = $total % 60
    if ($hours -lt 24) {
        if ($mins -gt 0) { return "${hours}h ${mins}m" }
        return "${hours}h"
    }

    $days = [int] [Math]::Floor($hours / 24)
    $rest = $hours % 24
    if ($rest -gt 0) { return "${days}d ${rest}h" }
    return "${days}d"
}

function Get-Percentile {
    <#
        Linear-interpolated percentile over an unsorted set. The number this tool reports
        as "typical" is a median rather than a mean on purpose: one target that sat out a
        weekend waiting for an allowance to reset would drag a mean far enough that the
        estimate stops meaning anything.
    #>
    param([double[]] $Values, [Parameter(Mandatory)] [double] $P)

    $sorted = @($Values | Sort-Object)
    if ($sorted.Count -eq 0) { return $null }
    if ($sorted.Count -eq 1) { return [double] $sorted[0] }

    $index = ($sorted.Count - 1) * $P
    $low = [int] [Math]::Floor($index)
    $high = [int] [Math]::Ceiling($index)
    if ($low -eq $high) { return [double] $sorted[$low] }
    return [double] ($sorted[$low] + ($sorted[$high] - $sorted[$low]) * ($index - $low))
}

function Get-TargetLogStats {
    <#
        What the log directory knows about each target: how many attempts it took, when it
        was first and last worked on, and how many minutes those attempts spanned.

        A target's cost is the SUM of its attempts, not the span from the first to the
        last. Attempts interleave - a target answered by hand days later still belongs to
        itself - and the span would quietly bill it for every other target's work done in
        between.

        Keyed by the sanitised name the log files carry, which is what New-LogPath writes.
    #>
    param([Parameter(Mandatory)] [string] $LogDir)

    $stats = [ordered]@{}
    if (-not (Test-Path $LogDir)) { return $stats }

    foreach ($file in Get-ChildItem -Path $LogDir -Filter 'phase-*.log' -File -ErrorAction SilentlyContinue) {
        if ($file.Name -notmatch '^phase-(?<target>.+)-(?<stamp>\d{8}-\d{6})\.log$') { continue }

        $name = $Matches['target']
        $start = [datetime]::ParseExact($Matches['stamp'], 'yyyyMMdd-HHmmss', $null)
        # A copied or restored log can carry a write time older than its own name. Clamping
        # keeps one such file from subtracting hours from the estimate.
        $end = if ($file.LastWriteTime -lt $start) { $start } else { $file.LastWriteTime }

        if (-not $stats.Contains($name)) {
            $stats[$name] = [pscustomobject]@{
                target   = $name
                attempts = 0
                minutes  = 0.0
                first    = $start
                last     = $end
                latest   = $start
                latestLog = $file.FullName
            }
        }

        $entry = $stats[$name]
        $entry.attempts++
        $entry.minutes += ($end - $start).TotalMinutes
        if ($start -lt $entry.first) { $entry.first = $start }
        if ($end -gt $entry.last) { $entry.last = $end }
        if ($start -gt $entry.latest) { $entry.latest = $start; $entry.latestLog = $file.FullName }
    }

    return $stats
}

function Get-LogSpend {
    <#
        What one attempt cost, read back from its own log.

        Every request carries its usage, so the log already knows the two numbers that
        decide the bill and nothing else reports: how many requests the target took, and
        how large the context had grown by the end. They multiply. A target that runs four
        hundred requests at half a million tokens of context is not four times a target
        that runs a hundred at two hundred thousand - it is ten.

        Streamed messages repeat their usage across events, so requests are counted by
        request_id and each one is recorded once.

        -TailLines reads only the end of the file, which is all that is needed to answer
        "how big is the context right now" for a run in progress. Parsing a finished 5 MB
        log takes a moment, so `spend` asks for it and the dashboard does not.
    #>
    param(
        [Parameter(Mandatory)] [string] $LogPath,
        [int] $TailLines = 0
    )

    $empty = [pscustomobject]@{ requests = 0; peak = 0; last = 0; read = 0; write = 0; fresh = 0; output = 0; weighted = 0; usd = 0.0 }
    if (-not (Test-Path $LogPath)) { return $empty }

    $lines = if ($TailLines -gt 0) { Get-Content -LiteralPath $LogPath -Tail $TailLines -ErrorAction SilentlyContinue }
             else { Get-Content -LiteralPath $LogPath -ErrorAction SilentlyContinue }

    $seen = @{}
    $lastCtx = 0
    # Each claude process ends with a result record carrying what it cost at API prices.
    # One log can hold several processes (a resume, a switch of account), so they add up.
    $usd = 0.0
    # The same record also carries that process's token totals, and they are the ones to
    # believe: a streamed message reports its usage before it has finished writing, so the
    # output counted request by request comes out a fraction of the real one. Requests of
    # a process whose result arrived are counted from it; the one still running, from its
    # requests.
    $segment = 0
    $closed = @{}
    $procUsd = 0.0
    foreach ($line in $lines) {
        # phasekit writes a note before every process it starts and none while one runs,
        # so a note is where one process's running cost total ends.
        if ($line.StartsWith($script:NoteMarker)) { $procUsd = 0.0; continue }
        # Unescaped quotes only: the same words quoted inside a tool result arrive as \".
        $m = [regex]::Match($line, '"total_cost_usd":([\d.eE+-]+)')
        if ($m.Success) {
            $usd += Get-CostIncrement -Total ([double]::Parse($m.Groups[1].Value, [cultureinfo]::InvariantCulture)) -Previous ([ref] $procUsd)
            try {
                $r = $line | ConvertFrom-Json
                if ($r.usage -and $null -ne $r.usage.output_tokens) { $closed[$segment] = $r.usage }
            } catch { }
            $segment++
            continue
        }
        # Antigravity: each agent_response step is one model request and carries its own
        # usage. Context is the fresh input plus the cached read; thinking counts as output.
        if ($line -match '"step_type":"agent_response"' -and $line -match '"usage"') {
            try { $ev = $line | ConvertFrom-Json } catch { continue }
            $s = $ev.step_update
            if (-not $s -or -not $s.usage) { continue }
            $u = $s.usage
            $rec = [pscustomobject]@{
                ctx   = [int64] $u.input_tokens + [int64] $u.cache_read_tokens
                read  = [int64] $u.cache_read_tokens
                write = [int64] 0
                fresh = [int64] $u.input_tokens
                out   = [int64] $u.output_tokens + [int64] $u.thinking_tokens
            }
            $seen["agy:$($s.conversation_id):$($s.step_index)"] = $rec
            $lastCtx = $rec.ctx
            continue
        }
        if ($line -notmatch '"request_id"') { continue }
        try { $ev = $line | ConvertFrom-Json } catch { continue }
        if ($ev.type -ne 'assistant') { continue }
        $rid = [string] $ev.request_id
        $u = $ev.message.usage
        if (-not $rid -or -not $u) { continue }
        $rec = [pscustomobject]@{
            ctx   = [int64] $u.input_tokens + [int64] $u.cache_creation_input_tokens + [int64] $u.cache_read_input_tokens
            read  = [int64] $u.cache_read_input_tokens
            write = [int64] $u.cache_creation_input_tokens
            fresh = [int64] $u.input_tokens
            out   = [int64] $u.output_tokens
            seg   = $segment
        }
        $seen[$rid] = $rec
        $lastCtx = $rec.ctx
    }

    if ($seen.Count -eq 0) { $empty.usd = $usd; return $empty }

    $vals = @($seen.Values)
    $read = ($vals | Measure-Object -Property read -Sum).Sum
    $write = ($vals | Measure-Object -Property write -Sum).Sum
    $fresh = ($vals | Measure-Object -Property fresh -Sum).Sum
    $out = ($vals | Measure-Object -Property out -Sum).Sum
    $peak = ($vals | Measure-Object -Property ctx -Maximum).Maximum

    # One comparable number, in units of a full-price input token: a cached read is a
    # tenth of one, writing the cache is a quarter more, and output is five. The ratios
    # are the published ones and the absolute number is meaningless - what it is for is
    # putting two targets next to each other honestly. It stays on the per-request counts
    # it has always used, so targets measured before and after this stay comparable; the
    # token totals below take the results' figures.
    $weighted = [int64] ($fresh + $read * 0.1 + $write * 1.25 + $out * 5)
    if ($closed.Count -gt 0) {
        $open = @($vals | Where-Object { -not $closed.ContainsKey($_.seg) })
        $read = [int64] ($open | Measure-Object -Property read -Sum).Sum
        $write = [int64] ($open | Measure-Object -Property write -Sum).Sum
        $fresh = [int64] ($open | Measure-Object -Property fresh -Sum).Sum
        $out = [int64] ($open | Measure-Object -Property out -Sum).Sum
        foreach ($u in $closed.Values) {
            $read += [int64] $u.cache_read_input_tokens
            $write += [int64] $u.cache_creation_input_tokens
            $fresh += [int64] $u.input_tokens
            $out += [int64] $u.output_tokens
        }
    }

    return [pscustomobject]@{
        requests = $seen.Count
        peak     = [int64] $peak
        last     = [int64] $lastCtx
        read     = [int64] $read
        write    = [int64] $write
        fresh    = [int64] $fresh
        output   = [int64] $out
        weighted = $weighted
        usd      = $usd
    }
}

function Get-CostIncrement {
    <#
        What one result record adds. A claude process that goes on after its turn ends - it
        is woken by a background command finishing - writes a result for every turn, and
        each carries the process's running total, not that turn's cost: measured
        2026-11-17, $1.88 after 21 turns, then $1.94 after 3 more. So within one process
        only the growth counts. A total smaller than the last one is a new process.
    #>
    param([double] $Total, [ref] $Previous)
    $add = if ($Total -ge $Previous.Value) { $Total - $Previous.Value } else { $Total }
    $Previous.Value = $Total
    return $add
}

# Parsed logs, by path, size and write time: a finished log never changes, and the live
# dashboard asks for the same ones on every refresh.
$script:LogSpendCache = @{}

function Get-TargetSpend {
    <#
        What one target has used so far, every attempt and every review included: the
        tokens by kind, the context it carries now, and what that would cost at API prices.
        That last figure is not a bill on a subscription; it is the one number that prices
        every kind of token and every model the same way, so it says how heavy the work is.
    #>
    param(
        [Parameter(Mandatory)] [string] $LogDir,
        [Parameter(Mandatory)] [string] $Target
    )
    $name = $Target -replace '[^\w.-]', '_'
    $sum = [pscustomobject]@{ requests = 0; fresh = [int64] 0; read = [int64] 0; write = [int64] 0; output = [int64] 0
                              weighted = [int64] 0; usd = 0.0; context = 0; reviewUsd = 0.0; reviewRequests = 0 }
    if (-not (Test-Path $LogDir)) { return $sum }
    $files = @(Get-ChildItem -Path $LogDir -File -ErrorAction SilentlyContinue |
               Where-Object { $_.Name -like "phase-$name-*.log" -or $_.Name -like "review-$name-*.log" } |
               Sort-Object LastWriteTime)
    foreach ($f in $files) {
        $key = "$($f.FullName)|$($f.Length)|$($f.LastWriteTime.Ticks)"
        $one = $script:LogSpendCache[$key]
        if (-not $one) { $one = Get-LogSpend -LogPath $f.FullName; $script:LogSpendCache[$key] = $one }
        if ($f.Name -like 'review-*') {
            $sum.reviewUsd += $one.usd
            $sum.reviewRequests += $one.requests
        } else {
            if ($one.last -gt 0) { $sum.context = $one.last }
        }
        $sum.requests += $one.requests
        $sum.fresh += $one.fresh; $sum.read += $one.read; $sum.write += $one.write; $sum.output += $one.output
        $sum.weighted += $one.weighted
        $sum.usd += $one.usd
    }
    return $sum
}

function Get-AccountReadings {
    <#
        What Claude itself said about each account's allowance, read from the logs: for each
        account and each window (five-hour, weekly, and any other Claude names), the latest
        reading - a share, or 100% when a request was refused - when that window resets, and
        when the reading was made.

        These are the only exact numbers there are: no published figure turns tokens into a
        share of a subscription. Claude Code sends both windows with every request (see
        Get-RateLimitReadings), the same numbers `/usage` shows. Logs from before it did
        carry a share only once a window was nearly used up (a warning, from about 90%) or
        spent; an account with no reading at all has simply not run in the logs read. A
        reading whose window has since reset is dropped: it describes a window that no
        longer exists.

        Readings belong to the account named by the last "[phasekit] account" line above
        them in the same log. Logs written before that line existed say nothing about which
        account they ran under, and are left out rather than guessed.
    #>
    param(
        [Parameter(Mandatory)] [string] $LogDir,
        [datetime] $Now = (Get-PhaseKitNow),
        [int] $Days = 8
    )
    $out = @{}
    if (-not (Test-Path $LogDir)) { return $out }
    $nowUnix = ConvertTo-UnixSeconds $Now.ToUniversalTime()
    $since = $Now.AddDays(-$Days)
    foreach ($f in @(Get-ChildItem -Path $LogDir -Filter '*.log' -File -ErrorAction SilentlyContinue | Where-Object { $_.LastWriteTime -ge $since })) {
        $key = "$($f.FullName)|$($f.Length)|$($f.LastWriteTime.Ticks)"
        $found = $script:ReadingsCache[$key]
        if ($null -eq $found) { $found = @(Read-LogReadings -LogPath $f.FullName); $script:ReadingsCache[$key] = $found }
        foreach ($r in $found) {
            if ($r.resetsAt -le $nowUnix) { continue }
            if (-not $out.ContainsKey($r.account)) { $out[$r.account] = @{} }
            $prev = $out[$r.account][$r.window]
            # Within one window the share only grows; a later window replaces an earlier one.
            # Of two equal shares the later reading is kept, so its time is the freshest.
            if (-not $prev -or $r.resetsAt -gt $prev.resetsAt -or
                ($r.resetsAt -eq $prev.resetsAt -and ($r.pct -gt $prev.pct -or ($r.pct -eq $prev.pct -and $r.t -gt $prev.t)))) {
                $out[$r.account][$r.window] = [pscustomobject]@{ pct = $r.pct; resetsAt = $r.resetsAt; t = $r.t }
            }
        }
    }
    return $out
}

$script:ReadingsCache = @{}

function Get-RateLimitReadings {
    <#
        The allowance readings in one `rate_limit_event` line, one per window:
        (window, status, util, resetsAt). util is $null when the line gives no share; a
        "rejected" status means 100% whatever it says.

        Claude Code sends, with every request, a `rate_limit_info.unifiedWindows` object that
        holds every window - measured on this repository's logs 2026-11-18, at shares as low
        as 6%:
            "unifiedWindows":{"five_hour":{"utilization":0.5,"resetsAt":1795040400,
                              "status":"allowed"},"seven_day":{"utilization":0.07,...}}
        These are the numbers `/usage` shows, with the same resets, and the status line gets
        the same two windows as rate_limits.five_hour and rate_limits.seven_day
        (https://code.claude.com/docs/en/statusline). Every window it names is read. The
        top-level fields describe one window, rateLimitType, and carry a utilization only in
        a warning; they are read too when that window is not among the unified ones, and
        they are all an older log has.
    #>
    param([Parameter(Mandatory)] [AllowEmptyString()] [string] $Line)
    $out = [System.Collections.Generic.List[object]]::new()
    $info = $null
    try { $info = (ConvertFrom-Json -InputObject $Line -ErrorAction Stop).rate_limit_info } catch { $info = $null }
    if ($info -is [pscustomobject]) {
        $named = @{}
        $unified = $info.unifiedWindows
        if ($unified -is [pscustomobject]) {
            foreach ($p in $unified.PSObject.Properties) {
                $w = $p.Value
                if ($w -isnot [pscustomobject] -or $null -eq $w.resetsAt) { continue }
                $named[$p.Name] = $true
                $out.Add([pscustomobject]@{
                    window   = $p.Name
                    status   = "$($w.status)"
                    util     = $(if ($null -ne $w.utilization) { [double] $w.utilization } else { $null })
                    resetsAt = [double] $w.resetsAt
                })
            }
        }
        $type = "$($info.rateLimitType)"
        if ($type -and -not $named.ContainsKey($type) -and $null -ne $info.resetsAt -and "$($info.status)") {
            $out.Add([pscustomobject]@{
                window   = $type
                status   = "$($info.status)"
                util     = $(if ($null -ne $info.utilization) { [double] $info.utilization } else { $null })
                resetsAt = [double] $info.resetsAt
            })
        }
        return $out.ToArray()
    }
    # Not JSON - a line cut short while it was being written: read it as the patterns always
    # did, the first of each field.
    $type = [regex]::Match($Line, '"rateLimitType":"([a-z_]+)"')
    $status = [regex]::Match($Line, '"status":"([a-z_]+)"')
    $resets = [regex]::Match($Line, '"resetsAt":(\d+)')
    if ($type.Success -and $status.Success -and $resets.Success) {
        $util = [regex]::Match($Line, '"utilization":([\d.]+)')
        $out.Add([pscustomobject]@{
            window   = $type.Groups[1].Value
            status   = $status.Groups[1].Value
            util     = $(if ($util.Success) { [double]::Parse($util.Groups[1].Value, [cultureinfo]::InvariantCulture) } else { $null })
            resetsAt = [double] $resets.Groups[1].Value
        })
    }
    return $out.ToArray()
}

function Read-LogReadings {
    <#
        Every allowance reading in one log, with the account it was made under and when
        (unix seconds): a rate_limit_event carries no time of its own, so it takes the
        latest timestamp above it, or the log's last write when there is none.
    #>
    param([Parameter(Mandatory)] [string] $LogPath)
    $marker = [regex]::Escape($script:NoteMarker) + ' account (\S+)'
    $inv = [cultureinfo]::InvariantCulture
    $utc = [Globalization.DateTimeStyles]::AdjustToUniversal -bor [Globalization.DateTimeStyles]::AssumeUniversal
    $account = $null
    $last = $null
    $written = $null
    $list = [System.Collections.Generic.List[object]]::new()
    $stream = [IO.FileStream]::new($LogPath, [IO.FileMode]::Open, [IO.FileAccess]::Read, [IO.FileShare]::ReadWrite)
    $reader = [IO.StreamReader]::new($stream)
    try {
        while ($null -ne ($line = $reader.ReadLine())) {
            if ($line.StartsWith($script:NoteMarker)) {
                $m = [regex]::Match($line, $marker)
                if ($m.Success) { $account = $m.Groups[1].Value }
                continue
            }
            if ($line.Contains('"timestamp":"')) {
                $ts = [regex]::Match($line, '^\{.*?"timestamp":"(\d{4}-\d\d-\d\dT[\d:.]+Z)"')
                if ($ts.Success) {
                    $t = [datetime]::Parse($ts.Groups[1].Value, $inv, $utc)
                    if ($null -eq $last -or $t -gt $last) { $last = $t }
                }
            }
            if (-not $account -or -not $line.StartsWith('{"type":"rate_limit_event"')) { continue }
            $when = if ($null -ne $last) { ConvertTo-UnixSeconds $last } else {
                if ($null -eq $written) { $written = ConvertTo-UnixSeconds (Get-Item -LiteralPath $LogPath).LastWriteTimeUtc }
                $written
            }
            foreach ($r in @(Get-RateLimitReadings -Line $line)) {
                $pct = if ($r.status -eq 'rejected') { 1.0 } elseif ($null -ne $r.util) { [double] $r.util } else { continue }
                $list.Add([pscustomobject]@{ account = $account; window = $r.window; pct = $pct
                                              resetsAt = $r.resetsAt; t = $when })
            }
        }
    }
    finally { $reader.Dispose(); $stream.Dispose() }
    return $list
}

function Format-AccountLines {
    <#
        The dashboard's lines for the accounts: Claude's own readings per account - each
        window's share and reset, and when the latest of them was made - the record of
        spent and expired accounts, and which one runs use.
    #>
    param(
        [Parameter(Mandatory)] $Readings,
        [object[]] $Accounts = @(Get-ClaudeAccounts),
        [string] $Active = '',
        $Limits = (Read-AccountLimits),
        [datetime] $Now = (Get-PhaseKitNow)
    )
    $inv = [cultureinfo]::InvariantCulture
    $lines = @()
    $names = @(@($Accounts | ForEach-Object { $_.name }) + @($Readings.Keys) | Select-Object -Unique)
    if ($names.Count -eq 0) { return $lines }
    $first = $true
    foreach ($n in $names) {
        $parts = @()
        $mine = if ($Readings.ContainsKey($n)) { $Readings[$n] } else { @{} }
        # The two windows Claude has always named first, then any other it names, by name.
        $windows = [System.Collections.Generic.List[object]]::new()
        $windows.Add(@('five_hour', '5h', 'HH:mm'))
        $windows.Add(@('seven_day', 'week', 'ddd HH:mm'))
        foreach ($k in @(@($mine.Keys) | Sort-Object)) {
            if ($k -notin @('five_hour', 'seven_day')) { $windows.Add(@($k, $k, 'ddd HH:mm')) }
        }
        $latest = $null
        foreach ($pair in $windows) {
            $r = $mine[$pair[0]]
            if ($r) {
                $reset = (ConvertFrom-UnixSeconds $r.resetsAt).ToLocalTime().ToString($pair[2], $inv)
                # Not {0:p0}: some cultures write "100 %", and this is read, not localised.
                $parts += ('{0} {1}% (resets {2})' -f $pair[1], [int] [math]::Round(100 * $r.pct), $reset)
                if ($null -ne $r.t -and ($null -eq $latest -or $r.t -gt $latest)) { $latest = [double] $r.t }
            }
        }
        if ($null -ne $latest) {
            $at = (ConvertFrom-UnixSeconds $latest).ToLocalTime()
            $fmt = if ($at.Date -eq $Now.Date) { 'HH:mm' } else { 'ddd HH:mm' }
            $parts += ('read {0}' -f $at.ToString($fmt, $inv))
        }
        $text = if ($parts.Count) { $parts -join '   ' } else { 'no reading from Claude in the last days'' logs' }
        if ($Limits -and $Limits.ContainsKey($n) -and $Limits[$n] -gt $Now) {
            $text += ('   set aside until {0}' -f $Limits[$n].ToString('ddd HH:mm', $inv))
        }
        $mark = if ($n -eq $Active) { '*' } else { ' ' }
        $head = if ($first) { '  accounts ' } else { '           ' }
        $lines += [pscustomobject]@{ text = ('{0}{1} {2,-6} {3}' -f $head, $mark, $n, $text)
                                     colour = $(if ($parts | Where-Object { $_ -match '100%' }) { 'Yellow' } else { 'DarkGray' }) }
        $first = $false
    }
    return $lines
}

function Format-TokenCount {
    param([double] $N)
    $inv = [cultureinfo]::InvariantCulture
    $away = [MidpointRounding]::AwayFromZero
    if ($N -ge 1e6) { return ([math]::Round($N / 1e6, 1, $away)).ToString($inv) + 'M' }
    if ($N -ge 1e4) { return ([math]::Round($N / 1e3, 0, $away)).ToString($inv) + 'k' }
    if ($N -ge 1e3) { return ([math]::Round($N / 1e3, 1, $away)).ToString($inv) + 'k' }
    return ([int64] $N).ToString($inv)
}

function Format-SpendLine {
    <# One line a person can read: what kinds of tokens, how many, and how heavy that is. #>
    param([Parameter(Mandatory)] $Spend)
    $inv = [cultureinfo]::InvariantCulture
    $parts = @(
        ('{0} requests' -f $Spend.requests)
        ('{0} new in' -f (Format-TokenCount $Spend.fresh))
        ('{0} cache read' -f (Format-TokenCount $Spend.read))
        ('{0} cache write' -f (Format-TokenCount $Spend.write))
        ('{0} out' -f (Format-TokenCount $Spend.output))
    )
    if ($Spend.usd -gt 0) { $parts += ('~$' + ([math]::Round($Spend.usd, 2)).ToString('0.00', $inv) + ' at API prices') }
    return ($parts -join ', ')
}

function Get-RunPace {
    <#
        Two honest answers to "how much longer", because there are two clocks and they
        disagree by an order of magnitude.

        `working` is the median target projected over what is left: what a target costs
        when the sequence is actually allowed to run. `observed` is the wall clock since
        the first target started, divided by the targets finished within it: what it has
        really cost, allowance resets, dropped links and sleeping laptops included.
        Quoting only the first is a promise the tool cannot keep; quoting only the second
        hides that most of the wait was never work.
    #>
    param(
        [double[]] $TargetMinutes,
        [AllowNull()] [System.Nullable[double]] $ElapsedMinutes,
        [int] $Finished,
        [int] $Remaining
    )

    $typical = Get-Percentile -Values $TargetMinutes -P 0.5
    $quick = Get-Percentile -Values $TargetMinutes -P 0.25

    $observed = $null
    if ($Finished -gt 0 -and $null -ne $ElapsedMinutes -and $ElapsedMinutes -gt 0) {
        $observed = [double] $ElapsedMinutes / $Finished
    }

    $workingLeft = $null
    if ($null -ne $typical) { $workingLeft = [double] $typical * $Remaining }

    $observedLeft = $null
    if ($null -ne $observed) { $observedLeft = [double] $observed * $Remaining }

    return [pscustomobject]@{
        samples         = @($TargetMinutes).Count
        typicalMinutes  = $typical
        quickMinutes    = $quick
        observedMinutes = $observed
        workingLeft     = $workingLeft
        observedLeft    = $observedLeft
    }
}

# ---------------------------------------------------------------------------------------
# The forecast: when the sequence will finish, allowance included.
#
# The pace above answers "how much work is left". A subscription answers a different
# question, "how much of it may run, and when": a five-hour window and a weekly one, each
# with its own reset. A sequence that needs 25 hours of work and has a quarter of its week
# left does not finish in 25 hours, and the only honest estimate walks the remaining work
# through both windows.
#
# Everything is read back from the logs:
# - what each target cost. Each session ends with a `result` record carrying its
#   total_cost_usd. That is the API-price equivalent, the closest public proxy for what an
#   allowance counts, and it already prices each model correctly.
# - when that cost was spent. A session's cost is spread over its requests in proportion
#   to their input-side tokens, so it can be placed inside the allowance windows.
# - how much a window holds. Every `rate_limit_event` names each window's share and reset:
#   Claude Code sends both windows with every request (Get-RateLimitReadings), and older
#   logs carry a share only in a warning or a rejection (100%). The cost spent inside that
#   window up to that moment, divided by the share, measures the window's size. The
#   owner's own use outside the sequence is not in these logs, so the size comes out on the
#   small side. That errs towards a later date, never an earlier one.
# ---------------------------------------------------------------------------------------

$script:AllowanceWindowHours = [ordered]@{ five_hour = 5; seven_day = 168 }

# The smallest share a window's size is measured from (see Get-AllowanceModel). It was a
# half while shares came only in warnings; Claude rounds them to two decimals.
$script:AllowanceReadingFloor = 0.05

# Price ratio against Opus, for a target that will run on another model. Used only to
# project targets not yet run: measured costs are already priced per model.
$script:ModelCostRatio = [ordered]@{ opus = 1.0; sonnet = 0.6; haiku = 0.2 }

function Get-ModelCostRatio {
    param([string] $Model)
    $m = "$Model".ToLowerInvariant()
    foreach ($k in $script:ModelCostRatio.Keys) { if ($m.Contains($k)) { return [double] $script:ModelCostRatio[$k] } }
    return 1.0
}

function ConvertFrom-UnixSeconds {
    param([double] $Seconds)
    return [DateTimeOffset]::FromUnixTimeMilliseconds([int64] ($Seconds * 1000)).UtcDateTime
}

function ConvertTo-UnixSeconds {
    param([datetime] $When)
    return [DateTimeOffset]::new($When.ToUniversalTime()).ToUnixTimeMilliseconds() / 1000.0
}

function Read-LogUsage {
    <#
        One log, reduced to what the forecast needs:
        - the requests, as (time, cost) pairs in unix seconds and USD;
        - the allowance events;
        - the minutes of real activity, which sum the gaps between events shorter than a
          quarter of an hour, so a night spent waiting for a reset is not billed as work;
        - the measured cost.

        A session that has not ended yet has no `result` record. Its cost is then
        `$null` and its requests carry only their input-side weight, for the caller to
        price with the ratio the finished sessions show.
    #>
    param([Parameter(Mandatory)] [string] $LogPath)

    $segments = [System.Collections.Generic.List[object]]::new()
    $current = $null
    $limits = [System.Collections.Generic.List[object]]::new()
    $prev = $null
    $last = $null
    $active = 0.0
    $inv = [Globalization.CultureInfo]::InvariantCulture
    $utc = [Globalization.DateTimeStyles]::AdjustToUniversal -bor [Globalization.DateTimeStyles]::AssumeUniversal

    $newSegment = { [pscustomobject]@{ requests = [ordered]@{}; usd = $null } }
    $procUsd = 0.0

    # Shared for writing: this log may be the one the running agent is appending to, and
    # [IO.File]::ReadLines opens with FileShare.Read, which makes that append fail for as
    # long as the read lasts - seconds on a long log. The runner took it as a start failure
    # and stopped the sequence.
    $stream = [System.IO.FileStream]::new($LogPath, [System.IO.FileMode]::Open, [System.IO.FileAccess]::Read,
                                          [System.IO.FileShare]::ReadWrite -bor [System.IO.FileShare]::Delete)
    $reader = [System.IO.StreamReader]::new($stream, [System.Text.Encoding]::UTF8)
    try {
    while ($null -ne ($line = $reader.ReadLine())) {
        $ts = [regex]::Match($line, '^\{.*?"timestamp":"(\d{4}-\d\d-\d\dT[\d:.]+Z)"')
        if ($ts.Success) {
            $t = [datetime]::Parse($ts.Groups[1].Value, $inv, $utc)
            if ($null -ne $prev) {
                $gap = ($t - $prev).TotalMinutes
                if ($gap -gt 0 -and $gap -lt 15) { $active += $gap }
            }
            if ($null -eq $prev -or $t -gt $prev) { $prev = $t }
            $last = $t
        }

        if ($line.StartsWith('{"type":"system","subtype":"init"')) {
            $current = & $newSegment
            $segments.Add($current)
            continue
        }

        if ($line.StartsWith('{"type":"assistant"') -and $line.Contains('"request_id"')) {
            if ($null -eq $current) { $current = & $newSegment; $segments.Add($current) }
            $rid = [regex]::Match($line, '"request_id":"([^"]+)"')
            if (-not $rid.Success -or $null -eq $last) { continue }
            $read = [regex]::Match($line, '"cache_read_input_tokens":(\d+)')
            $write = [regex]::Match($line, '"cache_creation_input_tokens":(\d+)')
            $fresh = [regex]::Match($line, '"input_tokens":(\d+)')
            $weight = 0.0
            if ($read.Success) { $weight += [double] $read.Groups[1].Value * 0.1 }
            if ($write.Success) { $weight += [double] $write.Groups[1].Value * 1.25 }
            if ($fresh.Success) { $weight += [double] $fresh.Groups[1].Value }
            # Streamed messages repeat a request; the first sighting dates it.
            if (-not $current.requests.Contains($rid.Groups[1].Value)) {
                $current.requests[$rid.Groups[1].Value] = [pscustomobject]@{ t = (ConvertTo-UnixSeconds $last); w = $weight }
            }
            continue
        }

        if ($line.StartsWith('{"type":"rate_limit_event"')) {
            # One reading per window the event names: both, in a log of today's Claude Code.
            $found = @(Get-RateLimitReadings -Line $line)
            if ($found.Count -eq 0) { continue }
            $when = if ($null -ne $last) { ConvertTo-UnixSeconds $last } else { ConvertTo-UnixSeconds (Get-Item -LiteralPath $LogPath).LastWriteTimeUtc }
            foreach ($r in $found) {
                $limits.Add([pscustomobject]@{
                    t        = $when
                    type     = $r.window
                    status   = $r.status
                    resetsAt = $r.resetsAt
                    util     = $r.util
                })
            }
            continue
        }

        if ($line.StartsWith($script:NoteMarker)) { $procUsd = 0.0; continue }

        if ($line.StartsWith('{"type":"result"') -or ($line.Contains('"type":"result"') -and $line.Contains('"total_cost_usd"'))) {
            $cost = [regex]::Match($line, '"total_cost_usd":([\d.eE+-]+)')
            if ($cost.Success -and $null -ne $current) {
                # A running total within one process: see Get-CostIncrement.
                $current.usd = Get-CostIncrement -Total ([double]::Parse($cost.Groups[1].Value, $inv)) -Previous ([ref] $procUsd)
                $current = $null
            }
        }
    }
    }
    finally { $reader.Dispose(); $stream.Dispose() }

    # Price the finished sessions; leave the open one for the caller.
    $requests = [System.Collections.Generic.List[object]]::new()
    $usd = 0.0
    $priced = $true
    $openWeight = 0.0
    foreach ($seg in $segments) {
        $reqs = @($seg.requests.Values)
        $total = ($reqs | Measure-Object -Property w -Sum).Sum
        if ($null -eq $seg.usd) {
            $priced = $false
            foreach ($r in $reqs) { $requests.Add([pscustomobject]@{ t = $r.t; usd = $null; w = $r.w }); $openWeight += $r.w }
            continue
        }
        $usd += $seg.usd
        foreach ($r in $reqs) {
            $share = if ($total -gt 0) { $seg.usd * $r.w / $total } else { $seg.usd / [Math]::Max(1, $reqs.Count) }
            $requests.Add([pscustomobject]@{ t = $r.t; usd = $share; w = $r.w })
        }
    }

    return [pscustomobject]@{
        requests   = @($requests)
        limits     = @($limits)
        active     = $active
        usd        = $usd
        priced     = $priced
        openWeight = $openWeight
        pricedWeight = [double] (($requests | Where-Object { $null -ne $_.usd } | Measure-Object -Property w -Sum).Sum)
    }
}

function Get-UsageHistory {
    <#
        Every log of the directory, read once and cached. Parsing tens of megabytes of
        stream-json takes a while, and a finished log never changes, so the cache is keyed
        by name, size and write time. Only the log being written is read again.
    #>
    param([Parameter(Mandatory)] [string] $LogDir)

    $cachePath = Join-Path $LogDir 'usage-cache.json'
    $cache = @{}
    if (Test-Path $cachePath) {
        try {
            $raw = Get-Content -LiteralPath $cachePath -Raw | ConvertFrom-Json
            foreach ($p in $raw.PSObject.Properties) { $cache[$p.Name] = $p.Value }
        } catch { $cache = @{} }
    }

    $files = [ordered]@{}
    $dirty = $false
    foreach ($file in Get-ChildItem -Path $LogDir -Filter 'phase-*.log' -File -ErrorAction SilentlyContinue | Sort-Object Name) {
        if ($file.Name -notmatch '^phase-(?<target>.+)-(?<stamp>\d{8}-\d{6})\.log$') { continue }
        # v2: a result's cost became the growth of its process's running total. Entries
        # written before that counted it twice and are read again.
        # v3: every window of a rate_limit_event's unifiedWindows is read, not only the one
        # it names at the top. Entries written before that miss the weekly readings.
        $key = 'v3|{0}|{1}|{2}' -f $file.Name, $file.Length, $file.LastWriteTimeUtc.Ticks
        $entry = $cache[$file.Name]
        if ($entry -and $entry.key -eq $key) {
            $usage = $entry.usage
        } else {
            $usage = Read-LogUsage -LogPath $file.FullName
            $cache[$file.Name] = [pscustomobject]@{ key = $key; usage = $usage }
            $dirty = $true
        }
        $files[$file.Name] = [pscustomobject]@{ target = $Matches['target']; usage = $usage }
    }

    if ($dirty) {
        try {
            $keep = @{}
            foreach ($name in $files.Keys) { $keep[$name] = $cache[$name] }
            $keep | ConvertTo-Json -Depth 6 -Compress | Set-Content -LiteralPath $cachePath -Encoding utf8
        } catch { }
    }

    # One USD per weight unit, from the finished sessions, prices the open one.
    $pricedUsd = 0.0; $pricedW = 0.0
    foreach ($f in $files.Values) { $pricedUsd += [double] $f.usage.usd; $pricedW += [double] $f.usage.pricedWeight }
    $usdPerWeight = if ($pricedW -gt 0) { $pricedUsd / $pricedW } else { 0.0 }

    $requests = [System.Collections.Generic.List[object]]::new()
    $limits = [System.Collections.Generic.List[object]]::new()
    $targets = [ordered]@{}
    foreach ($f in $files.Values) {
        $u = $f.usage
        $cost = [double] $u.usd + [double] $u.openWeight * $usdPerWeight
        foreach ($r in @($u.requests)) {
            $price = if ($null -ne $r.usd) { [double] $r.usd } else { [double] $r.w * $usdPerWeight }
            $requests.Add([pscustomobject]@{ t = [double] $r.t; usd = $price })
        }
        foreach ($l in @($u.limits)) { $limits.Add($l) }
        if (-not $targets.Contains($f.target)) {
            $targets[$f.target] = [pscustomobject]@{ target = $f.target; usd = 0.0; active = 0.0; lastT = 0.0; firstT = 0.0 }
        }
        $targets[$f.target].usd += $cost
        $targets[$f.target].active += [double] $u.active
        $lastReq = @($u.requests | ForEach-Object { [double] $_.t } | Sort-Object -Descending)
        if ($lastReq.Count -gt 0 -and $lastReq[0] -gt $targets[$f.target].lastT) { $targets[$f.target].lastT = $lastReq[0] }
        if ($lastReq.Count -gt 0 -and ($targets[$f.target].firstT -eq 0 -or $lastReq[-1] -lt $targets[$f.target].firstT)) { $targets[$f.target].firstT = $lastReq[-1] }
    }

    return New-SpendIndex -Requests @($requests) -Limits @($limits) -Targets $targets -UsdPerWeight $usdPerWeight
}

function New-SpendIndex {
    <#
        The requests sorted by time, with a running total beside them, so the spend
        between two moments is two binary searches rather than a pass over every request.
        A forecast asks that question once per allowance reading, and a long sequence has
        tens of thousands of requests.
    #>
    param([object[]] $Requests, [object[]] $Limits, $Targets = [ordered]@{}, [double] $UsdPerWeight = 0)

    $sorted = @($Requests | Sort-Object t)
    $times = [double[]]::new($sorted.Count)
    $cum = [double[]]::new($sorted.Count)
    $run = 0.0
    for ($i = 0; $i -lt $sorted.Count; $i++) {
        $run += [double] $sorted[$i].usd
        $times[$i] = [double] $sorted[$i].t
        $cum[$i] = $run
    }
    return [pscustomobject]@{
        times        = $times
        cum          = $cum
        limits       = @($Limits | Sort-Object t)
        targets      = $Targets
        usdPerWeight = $UsdPerWeight
    }
}

function Get-SpendBefore {
    # Total spent at or before $At.
    param($History, [double] $At)
    $times = $History.times
    if ($times.Count -eq 0) { return 0.0 }
    $i = [Array]::BinarySearch($times, $At)
    if ($i -lt 0) { $i = (-bnot $i) - 1 }
    else { while ($i + 1 -lt $times.Count -and $times[$i + 1] -eq $At) { $i++ } }
    if ($i -lt 0) { return 0.0 }
    return [double] $History.cum[$i]
}

function Get-FirstRequestAfter {
    # The time of the first request strictly after $After, or $null.
    param($History, [double] $After)
    $times = $History.times
    if ($times.Count -eq 0) { return $null }
    $i = [Array]::BinarySearch($times, $After)
    if ($i -lt 0) { $i = -bnot $i } else { while ($i -lt $times.Count -and $times[$i] -le $After) { $i++ } }
    if ($i -ge $times.Count) { return $null }
    return [double] $times[$i]
}

function Get-SpendBetween {
    param($History, [double] $From, [double] $To)
    if ($To -lt $From) { return 0.0 }
    return (Get-SpendBefore -History $History -At $To) - (Get-SpendBefore -History $History -At ($From - 0.0005))
}

function Get-AllowanceModel {
    <#
        How large each allowance window is, and how full each one is now.

        A window's size is measured once per window, from its last reading: the share
        Claude reports with every request (a warning, in an older log), or a rejection,
        which means 100%. The last reading has the most spend behind it. Claude rounds a
        share to two decimals, so a reading under $script:AllowanceReadingFloor would scale
        a rounding error of more than a tenth into the size, and it is not used for one.
        Allowances change between weeks, so the weekly size is the most recent week's. The
        five-hour size is the median of the last ten windows, which vary with whatever else
        the account did in them.

        Now: the weekly window keeps a fixed weekly cadence, so a reset that has passed
        is carried forward by whole weeks. A five-hour window opens with the first request
        after the previous one closed, so once its reset has passed it counts as empty.
        How full the current window is starts from its latest reading, whatever its share,
        plus what was spent after it. `reading` is that latest share as Claude gave it, so
        a window whose size cannot be measured yet still shows how full it is.
    #>
    param(
        [Parameter(Mandatory)] $History,
        [Parameter(Mandatory)] [double] $Now
    )

    $model = [ordered]@{}
    foreach ($type in $script:AllowanceWindowHours.Keys) {
        $len = $script:AllowanceWindowHours[$type] * 3600.0
        $events = @($History.limits | Where-Object { $_.type -eq $type } | Sort-Object t)
        $readingOf = {
            param($e)
            if ($e.status -eq 'rejected') { return 1.0 }
            if ($null -ne $e.util) { return [double] $e.util }
            return $null
        }

        $sizes = @()
        foreach ($g in @($events | Group-Object resetsAt | Sort-Object { [double] $_.Name })) {
            $last = @($g.Group | Where-Object { $u = & $readingOf $_; $null -ne $u -and $u -ge $script:AllowanceReadingFloor } | Sort-Object t | Select-Object -Last 1)
            if ($last.Count -eq 0) { continue }
            $u = & $readingOf $last[0]
            $spent = Get-SpendBetween -History $History -From ([double] $g.Name - $len) -To $last[0].t
            if ($spent -gt 0) { $sizes += $spent / $u }
        }
        $size = if ($sizes.Count -eq 0) { $null }
                elseif ($type -eq 'seven_day') { [double] $sizes[-1] }
                else { Get-Percentile -Values @($sizes | Select-Object -Last 10) -P 0.5 }

        $end = $null
        if ($events.Count -gt 0) {
            $end = [double] $events[-1].resetsAt
            if ($type -eq 'seven_day') { while ($end -le $Now) { $end += $len } }
            elseif ($end -le $Now) {
                # The window the logs last named has closed. If work went on after it, the
                # first request after the close opened the current one.
                $opened = Get-FirstRequestAfter -History $History -After $end
                $end = if ($null -ne $opened -and $opened + $len -gt $Now) { $opened + $len } else { $null }
            }
        }

        $used = 0.0
        $measured = $null
        if ($null -ne $end) {
            $reading = @($events | Where-Object { $_.resetsAt -eq $end -and $null -ne (& $readingOf $_) } | Select-Object -Last 1)
            if ($reading.Count -gt 0) { $measured = [double] (& $readingOf $reading[0]) }
            if ($null -ne $size -and $size -gt 0) {
                $from = $end - $len
                $base = 0.0
                # The reading already holds the request it came with, made at its time: only
                # what was spent after it is added (the size counted spend up to and at it).
                if ($reading.Count -gt 0) { $base = $measured; $from = $reading[0].t + 0.001 }
                $used = $base + (Get-SpendBetween -History $History -From $from -To $Now) / $size
            }
            elseif ($null -ne $measured) { $used = $measured }
        }

        $model[$type] = [pscustomobject]@{
            type     = $type
            hours    = $script:AllowanceWindowHours[$type]
            size     = $size
            readings = $sizes.Count
            used     = [Math]::Min(1.0, $used)
            reading  = $measured
            resetsAt = $end
        }
    }
    return [pscustomobject] $model
}

function Invoke-ForecastWalk {
    <#
        Walks the remaining work through the allowance windows, minute by minute of work
        rather than of clock, and returns when it ends.

        Each piece of work is (minutes, usd). While a window has room, work runs at the
        piece's own spending rate. A window that is full stops the clock until its reset.
        A window whose size is unknown never stops it. Between targets the gates and the
        merge run, which spend no allowance: -OverheadMinutes.

        Pure: everything it knows comes in through its parameters, so a test can give it
        a week that does not exist.
    #>
    param(
        [Parameter(Mandatory)] [object[]] $Work,
        [Parameter(Mandatory)] $Allowance,
        [Parameter(Mandatory)] [double] $Now,
        [double] $OverheadMinutes = 8
    )

    $t = $Now
    $win = @{}
    foreach ($type in $script:AllowanceWindowHours.Keys) {
        $a = $Allowance.$type
        $win[$type] = [pscustomobject]@{
            len  = $script:AllowanceWindowHours[$type] * 3600.0
            size = $(if ($a -and $a.size) { [double] $a.size } else { $null })
            used = $(if ($a -and $a.size) { [double] $a.used * [double] $a.size } else { 0.0 })
            end  = $(if ($a) { $a.resetsAt } else { $null })
            fixed = ($type -eq 'seven_day')
        }
    }
    $waits = 0

    foreach ($piece in $Work) {
        $left = [double] $piece.minutes * 60.0
        if ($left -le 0) { continue }
        $rate = [double] $piece.usd / $left
        $guard = 0
        while ($left -gt 0.5 -and $guard -lt 100000) {
            $guard++
            # Windows that ended give their room back.
            foreach ($w in $win.Values) {
                if ($null -ne $w.end -and $t -ge $w.end) {
                    $w.used = 0.0
                    if ($w.fixed) { while ($t -ge $w.end) { $w.end += $w.len } } else { $w.end = $null }
                }
                if ($null -eq $w.end -and -not $w.fixed) { $w.end = $t + $w.len }
            }

            $step = $left
            $blocked = $null
            foreach ($w in $win.Values) {
                if ($null -ne $w.end) { $step = [Math]::Min($step, $w.end - $t) }
                if ($null -eq $w.size -or $rate -le 0) { continue }
                $room = $w.size - $w.used
                if ($room -le 1e-9) { if ($null -eq $blocked -or $w.end -gt $blocked.end) { $blocked = $w } ; continue }
                $step = [Math]::Min($step, $room / $rate)
            }

            if ($null -ne $blocked) {
                $t = $blocked.end
                $waits++
                continue
            }

            $step = [Math]::Max($step, 1.0)
            $t += $step
            $left -= $step
            foreach ($w in $win.Values) { $w.used += $step * $rate }
        }
        $t += $OverheadMinutes * 60.0
    }

    return [pscustomobject]@{ finish = $t; waits = $waits }
}

function Get-CompletionForecast {
    <#
        When the sequence ends, as three walks: the quickest quarter of recent targets,
        the typical one and the slowest quarter. Recent means the last -Recent finished
        targets, because the model, the effort and the size of the work drift over a
        sequence, and the forecast should follow the run as it is now.

        A target that will run on another model is priced by the model ratio. A target
        already running owes what is left of a typical one, never less than a tenth.

        It assumes the machine stays on and nothing stops for a person. The observed pace
        on the dashboard is the other half of the story.

        -Elsewhere says where the work goes when the measured allowance is full. The
        windows are measured from every account's logs together, so on their own they
        describe one pool. Measured 2026-11-17: the pool read 100% of the week and the
        forecast waited for Friday's reset, while another account with its whole week was
        already doing the work and limitFallback stood behind it.
        - 'none': nowhere; a full window waits for its reset.
        - 'account': another Claude account is free now (switchAccounts), so the walk
          starts on an empty allowance. Its windows still fill and wait.
        - 'fallback': limitFallback takes over whenever Claude is spent, so no allowance
          stops the clock.
    #>
    param(
        [Parameter(Mandatory)] $Frame,
        [Parameter(Mandatory)] $History,
        [int] $Recent = 12,
        [Nullable[datetime]] $At = $null,
        [ValidateSet('none', 'account', 'fallback')] [string] $Elsewhere = 'none'
    )

    # PowerShell unwraps a Nullable, so a given -At is already a [datetime] here.
    $nowUtc = if ($null -ne $At) { ([datetime] $At).ToUniversalTime() } else { (Get-PhaseKitNow).ToUniversalTime() }
    $now = ConvertTo-UnixSeconds $nowUtc

    $done = @($Frame.rows | Where-Object { $_.state -eq 'done' })
    $samples = @()
    foreach ($row in $done) {
        $name = $row.target -replace '[^\w.-]', '_'
        if (-not $History.targets.Contains($name)) { continue }
        $h = $History.targets[$name]
        if ($h.active -le 0 -or $h.usd -le 0) { continue }
        $ratio = Get-ModelCostRatio $row.model
        $samples += [pscustomobject]@{ minutes = $h.active; usdOpus = $h.usd / $ratio; lastT = $h.lastT }
    }
    $samples = @($samples | Sort-Object lastT | Select-Object -Last $Recent)

    # Between two targets the gates, the review and the merge run, and none of them is in
    # an agent's log. Measured as the gap from one target's last request to the next
    # one's first. A gap of two hours or more was a wait - a limit, a question - and
    # tells nothing about the overhead. Measured on TabDeclutter 2026-11-17: the agent's
    # own minutes matched the clock, and the fixed 8 minutes this replaces put the end of
    # four targets three hours early.
    $overhead = 8.0
    $spans = @($History.targets.Values | Where-Object { $_.firstT -gt 0 -and $_.lastT -gt 0 -and $_.lastT -le $now } | Sort-Object firstT)
    $gaps = @()
    for ($i = 1; $i -lt $spans.Count; $i++) {
        $gap = ($spans[$i].firstT - $spans[$i - 1].lastT) / 60.0
        if ($gap -gt 0 -and $gap -lt 120) { $gaps += $gap }
    }
    $gaps = @($gaps | Select-Object -Last $Recent)
    if ($gaps.Count -ge 3) { $overhead = Get-Percentile -Values $gaps -P 0.5 }

    $allowance = Get-AllowanceModel -History $History -Now $now
    $walkAllowance = switch ($Elsewhere) {
        'fallback' { [pscustomobject]@{ five_hour = $null; seven_day = $null } }
        'account' {
            $fresh = [ordered]@{}
            foreach ($type in $script:AllowanceWindowHours.Keys) {
                $a = $allowance.$type
                $fresh[$type] = [pscustomobject]@{
                    size     = $(if ($a) { $a.size } else { $null })
                    used     = 0.0
                    # A five-hour window opens with the first request; a week is assumed
                    # to start now, its real start being unknown.
                    resetsAt = $(if ($type -eq 'seven_day') { $now + $script:AllowanceWindowHours[$type] * 3600.0 } else { $null })
                }
            }
            [pscustomobject] $fresh
        }
        default { $allowance }
    }
    $result = [ordered]@{
        now       = $nowUtc
        samples   = $samples.Count
        overheadMinutes = $overhead
        elsewhere = $Elsewhere
        allowance = $allowance
        quick     = $null
        typical   = $null
        slow      = $null
        workMinutes = $null
    }
    if ($samples.Count -eq 0) { return [pscustomobject] $result }

    $pending = @($Frame.rows | Where-Object { $_.state -ne 'done' })
    foreach ($q in @(@('quick', 0.25), @('typical', 0.5), @('slow', 0.75))) {
        $minutes = Get-Percentile -Values @($samples | ForEach-Object { $_.minutes }) -P $q[1]
        $usd = Get-Percentile -Values @($samples | ForEach-Object { $_.usdOpus }) -P $q[1]
        $work = @()
        $total = 0.0
        foreach ($row in $pending) {
            $m = $minutes; $c = $usd * (Get-ModelCostRatio $row.model)
            if ($row.state -in @('running', 'stalled', 'merging')) {
                $name = $row.target -replace '[^\w.-]', '_'
                if ($History.targets.Contains($name)) {
                    $h = $History.targets[$name]
                    $m = [Math]::Max($minutes - $h.active, $minutes * 0.1)
                    $c = [Math]::Max($c - $h.usd, $c * 0.1)
                }
            }
            $work += [pscustomobject]@{ minutes = $m; usd = $c }
            $total += $m
        }
        $walk = Invoke-ForecastWalk -Work $work -Allowance $walkAllowance -Now $now -OverheadMinutes $overhead
        $result[$q[0]] = [pscustomobject]@{
            finish = (ConvertFrom-UnixSeconds $walk.finish)
            waits  = $walk.waits
            workMinutes = $total
        }
    }
    return [pscustomobject] $result
}

function ConvertTo-ForecastSummary {
    <#
        The forecast as plain data, local times in ISO 8601, for another tool to read
        (`phasekit forecast -Json`). Every field is null when the logs cannot answer it yet.
    #>
    param($Forecast)

    $iso = { param($utc) if ($null -eq $utc) { $null } else { $utc.ToLocalTime().ToString('yyyy-MM-ddTHH:mm:ss') } }
    $window = {
        param($a)
        if ($null -eq $a) { return $null }
        [ordered]@{
            used     = $(if ($null -ne $a.size -or $null -ne $a.reading) { [Math]::Round([double] $a.used, 3) } else { $null })
            resetsAt = $(if ($null -ne $a.resetsAt) { & $iso (ConvertFrom-UnixSeconds $a.resetsAt) } else { $null })
            sizeUsd  = $(if ($null -ne $a.size) { [Math]::Round([double] $a.size, 1) } else { $null })
            readings = $a.readings
        }
    }
    if ($null -eq $Forecast) { return [ordered]@{ available = $false } }
    return [ordered]@{
        available   = ($null -ne $Forecast.typical)
        samples     = $Forecast.samples
        quick       = $(if ($Forecast.quick) { & $iso $Forecast.quick.finish } else { $null })
        typical     = $(if ($Forecast.typical) { & $iso $Forecast.typical.finish } else { $null })
        slow        = $(if ($Forecast.slow) { & $iso $Forecast.slow.finish } else { $null })
        workMinutes = $(if ($Forecast.typical) { [Math]::Round($Forecast.typical.workMinutes) } else { $null })
        fiveHour    = (& $window $Forecast.allowance.five_hour)
        sevenDay    = (& $window $Forecast.allowance.seven_day)
    }
}

function Format-ForecastLines {
    <#
        The dashboard's lines for the forecast: when it ends, and how full each allowance
        window is. Returns (text, colour) pairs so the caller decides how to print them.
    #>
    param($Forecast)

    if ($null -eq $Forecast -or $null -eq $Forecast.typical) { return @() }
    $inv = [Globalization.CultureInfo]::InvariantCulture
    $when = { param($utc) $utc.ToLocalTime().ToString('ddd dd/MM HH:mm', $inv) }
    $day = { param($utc) $utc.ToLocalTime().ToString('ddd dd/MM', $inv) }

    $lines = @()
    $lines += [pscustomobject]@{
        text   = ('  forecast  ends ~{0} if it keeps running   (between {1} and {2})' -f `
                  (& $when $Forecast.typical.finish), (& $day $Forecast.quick.finish), (& $day $Forecast.slow.finish))
        colour = 'Green'
    }
    $parts = @()
    # "31%", as en-US and it-IT write it, in every culture: the invariant one (pwsh on Linux
    # without a LANG) writes "31 %" (docs/port-notes.md, 3.11).
    $percent = $inv.NumberFormat.Clone()
    $percent.PercentPositivePattern = 1
    $percent.PercentNegativePattern = 1
    foreach ($pair in @(@('five_hour', '5h'), @('seven_day', 'week'))) {
        $a = $Forecast.allowance.($pair[0])
        # A window whose size is not known yet still has Claude's own share, when it gave one.
        if ($null -eq $a -or ($null -eq $a.size -and $null -eq $a.reading)) { $parts += ('{0} not measured yet' -f $pair[1]); continue }
        $reset = if ($null -ne $a.resetsAt) {
            $r = ConvertFrom-UnixSeconds $a.resetsAt
            $fmt = if ($pair[0] -eq 'five_hour') { 'HH:mm' } else { 'ddd dd/MM HH:mm' }
            ', resets ' + $r.ToLocalTime().ToString($fmt, $inv)
        } else { '' }
        $parts += ('{0} {1} used{2}' -f $pair[1], ([double] $a.used).ToString('P0', $percent), $reset)
    }
    $after = switch ("$($Forecast.elsewhere)") {
        'fallback' { '; when spent, limitFallback takes over, so the forecast waits for no reset' }
        'account'  { '; a free account takes over now' }
        default    { '' }
    }
    $lines += [pscustomobject]@{ text = ('  allowance ' + ($parts -join '   ') + '   (estimated, all accounts together' + $after + ')'); colour = 'DarkGray' }
    return $lines
}

function Step-MarkdownFence {
    param(
        [AllowEmptyString()] [string] $Line,
        $Fence
    )
    if ($null -eq $Fence) {
        if ($Line -match '^ {0,3}(?:(?<bt>`{3,})[^`]*|(?<tl>~{3,}).*)$') {
            $marker = if ($Matches['bt']) { $Matches['bt'] } else { $Matches['tl'] }
            return @{ char = $marker[0]; len = $marker.Length }
        }
        return $null
    }
    $esc = [regex]::Escape([string] $Fence.char)
    if ($Line -match ('^ {0,3}' + $esc + '{' + $Fence.len + ',}[ \t]*$')) {
        return $null
    }
    return $Fence
}

function Get-LedgerLabels {
    <#
        The plan's own words for each target, so the dashboard names a target the way its
        author does rather than printing "G.8" twice.
    #>
    param([string[]] $PlanLines)

    $labels = @{}
    $fence = $null
    foreach ($line in @($PlanLines)) {
        $nextFence = Step-MarkdownFence -Line $line -Fence $fence
        $fenced = ($null -ne $fence) -or ($null -ne $nextFence)
        $fence = $nextFence
        if ($fenced) { continue }
        if ($line -match '^\s*- \[( |x)\]\s+(?<target>\S+)\s+(?<label>.+?)\s*$') {
            $key = $Matches['target']
            if (-not $labels.ContainsKey($key)) { $labels[$key] = $Matches['label'] }
        }
    }
    return $labels
}

function Get-PlanOutline {
    <#
        The plan, read as a table of contents: what each phase is for, what each target
        inside it is called, and the sentence its author opened it with.

        The ledger at the bottom of a plan is a list of one-line labels, which is enough
        to draw a progress bar and not enough to answer "what is this cycle actually
        doing". That answer is already written - in the headings and the opening line of
        every section - and until now nothing read it. Nobody should have to open a
        two-thousand-line plan to find out what H.5 was about.

        Parsed, deliberately, from the shape a plan already has rather than from markup
        invented for this: `## <n>. PHASE <key> - <title>` for a phase, `### <target> -
        <title>` for a target. A heading naming several phases at once ("PHASE E and F")
        gives its title to each of them.

        Returns:
            phases    key -> title
            targets   target -> @{ title; summary; line; body }
    #>
    param([string[]] $PlanLines)

    $lines = @($PlanLines)
    $phases = @{}
    $targets = @{}
    $order = [System.Collections.Generic.List[string]]::new()
    $starts = @{}

    $fence = $null
    for ($i = 0; $i -lt $lines.Count; $i++) {
        $line = $lines[$i]
        $nextFence = Step-MarkdownFence -Line $line -Fence $fence
        $fenced = ($null -ne $fence) -or ($null -ne $nextFence)
        $fence = $nextFence
        if ($fenced) { continue }

        if ($line -match '^##\s+(?:[\w]+\.\s*)?PHASE\s+(?<keys>[^—–-]+?)\s*[—–-]+\s*(?<title>.+?)\s*$') {
            $title = $Matches['title']
            foreach ($key in ($Matches['keys'] -split '(?:\s+and\s+|\s*,\s*|\s*/\s*)')) {
                $k = $key.Trim()
                if ($k) { $phases[$k] = $title }
            }
            continue
        }

        if ($line -match '^###\s+(?<target>[A-Za-z0-9]+\.\d+)\s*[—–-]*\s*(?<title>.*?)\s*$') {
            $t = $Matches['target']
            if (-not $targets.ContainsKey($t)) {
                $targets[$t] = [pscustomobject]@{
                    target  = $t
                    title   = $Matches['title']
                    summary = ''
                    line    = $i
                    body    = @()
                }
                [void] $order.Add($t)
                $starts[$t] = $i
            }
        }
    }

    # A section runs to the next heading of any level. Done in a second pass because the
    # end of one section is only known once the next has been found.
    for ($n = 0; $n -lt $order.Count; $n++) {
        $t = $order[$n]
        $from = $starts[$t] + 1
        $to = $lines.Count - 1
        $fence = $null
        for ($j = $from; $j -lt $lines.Count; $j++) {
            $nextFence = Step-MarkdownFence -Line $lines[$j] -Fence $fence
            $fenced = ($null -ne $fence) -or ($null -ne $nextFence)
            $fence = $nextFence
            if (-not $fenced -and $lines[$j] -match '^#{1,3}\s') { $to = $j - 1; break }
        }
        if ($to -lt $from) { $targets[$t].body = @() }
        else { $targets[$t].body = $lines[$from..$to] }

        # The opening sentence, which in a well-written plan is the one that says why the
        # task exists. The file list and the constraint blocks are answers to other
        # questions, so they are skipped rather than summarised.
        $sentence = ''
        $para = [System.Collections.Generic.List[string]]::new()
        $current = [System.Collections.Generic.List[string]]::new()
        $skip = $false
        foreach ($b in (@($targets[$t].body) + @(''))) {
            $trim = $b.Trim()
            if (-not $trim) {
                # End of a paragraph. A file list or a constraint block answers a
                # different question, so it is dropped whole rather than line by line —
                # reading it line by line is how the tail of a path list became a summary.
                if (-not $skip -and $current.Count -gt 0) { foreach ($c in $current) { $para.Add($c) }; break }
                $current.Clear()
                $skip = $false
                continue
            }
            if ($current.Count -eq 0 -and $trim -match '^(\*\*)?(Files|Vincolo|Constraint|Acceptance|Scope)\b') { $skip = $true }
            # A list, a quote, a table row or a heading - but NOT bold prose. "**This
            # task**" opens half the sections in a well-written plan, and reading its
            # leading asterisks as a bullet skipped exactly the paragraph worth showing.
            if ($current.Count -eq 0 -and $trim -match '^(?:[-+>|#]\s|\*\s|\|)') { $skip = $true }
            $current.Add($trim)
        }
        if ($para.Count -gt 0) {
            $text = ($para -join ' ') -replace '\s+', ' '
            $text = $text -replace '`', '' -replace '\*\*', '' -replace '\*', ''
            # Whole sentences, up to a couple of lines of terminal. Cutting at the first
            # full stop reads badly when a section opens with a four-word one; cutting at
            # a character count reads worse, because it stops mid-clause.
            $sentence = $text
            if ($text.Length -gt 170) {
                $cuts = [regex]::Matches($text.Substring(0, 170), '[.:;]\s')
                $sentence = if ($cuts.Count -gt 0) { $text.Substring(0, $cuts[$cuts.Count - 1].Index + 1) }
                            else { $text.Substring(0, 170) }
            }
        }
        $targets[$t].summary = $sentence
    }

    return [pscustomobject]@{ phases = $phases; targets = $targets }
}

function Get-PlanReferenceFindings {
    <#
        The references of Test-PlanLint: every backticked name that follows the label
        planReferenceLabel ("Reference:") in a task section, up to the end of that
        paragraph. A relative path ("tools/watchdog.ps1") must exist under codeDir; any
        other name ("Get-PlanOutline") must be one `git grep -F -w` finds in codeDir.

        The label may carry a qualifier before its colon ("Reference, in the CLI:"), the
        way the port tasks write it. The plan and the prompts file are left out of the
        search: they quote every reference, so searching them would find all of them.

        One git grep finds most names at once; each name it did not report is asked
        again on its own, so two names that overlap on a line cannot hide each other.
        Returns lint findings, all warnings.
    #>
    param(
        [Parameter(Mandatory)] $Config,
        [Parameter(Mandatory)] $Outline,
        [string[]] $TaskIds,
        [string] $PlanName
    )

    $out = [System.Collections.Generic.List[object]]::new()
    $label = ([string] $Config.planReferenceLabel).Trim().TrimEnd(':').Trim()
    if (-not $label) { return @() }
    $labelPattern = '(?i)(?<![\w-])' + [regex]::Escape($label) + '(?:,[^:`]*)?:'

    # Every cited name, with the plan line it is on.
    $refs = [System.Collections.Generic.List[object]]::new()
    foreach ($id in @($TaskIds)) {
        if (-not $Outline.targets.ContainsKey($id)) { continue }
        $t = $Outline.targets[$id]
        $body = @($t.body) + @('')
        $para = [System.Collections.Generic.List[string]]::new()
        $paraStart = 0
        for ($k = 0; $k -lt $body.Count; $k++) {
            $text = [string] $body[$k]
            if ($text.Trim()) {
                if ($para.Count -eq 0) { $paraStart = $k }
                $para.Add($text)
                continue
            }
            if ($para.Count -eq 0) { continue }
            $joined = $para -join "`n"
            $para.Clear()
            # The label counts only in prose: a plan that writes about the label (as this
            # one does, "the label `Reference:`") is not citing anything. Code spans are
            # blanked to the same length, so a match keeps its position in the text.
            $prose = [regex]::Replace($joined, '`[^`]*`', { param($s) ' ' * $s.Value.Length })
            $m = [regex]::Match($prose, $labelPattern)
            if (-not $m.Success) { continue }
            $from = $m.Index + $m.Length
            foreach ($b in [regex]::Matches($joined.Substring($from), '`([^`]+)`')) {
                $name = $b.Groups[1].Value.Trim()
                if (-not $name) { continue }
                $offset = ([regex]::Matches($joined.Substring(0, $from + $b.Index), "`n")).Count
                # body[k] is plan line (heading line, 0-based) + 2 + k, counted from 1.
                $refs.Add([pscustomobject]@{ id = $id; name = $name; line = $t.line + 2 + $paraStart + $offset })
            }
        }
    }
    if ($refs.Count -eq 0) { return @() }

    $codeDir = $Config.codeDir
    $isPath = { param($n) ($n -match '[\\/]') -and ($n -notmatch '^\w+://') -and -not [IO.Path]::IsPathRooted($n) }

    # Paths: they exist or they do not. A glob ("tests/*.tests.ps1") exists if it matches.
    $missing = @{}
    foreach ($r in @($refs | Where-Object { & $isPath $_.name })) {
        $full = Join-Path $codeDir $r.name
        $there = if ($r.name -match '[*?]') { Test-Path -Path $full } else { Test-Path -LiteralPath $full }
        if (-not $there) { $missing[$r.name] = 'path' }
    }

    # Names: one search for all of them, then one each for those it did not report.
    $names = @($refs | Where-Object { -not (& $isPath $_.name) } | ForEach-Object { $_.name } | Select-Object -Unique)
    $exclude = @()
    foreach ($f in @($Config.plan, $Config.prompts)) {
        if (-not $f) { continue }
        $rel = [IO.Path]::GetRelativePath($codeDir, $f)
        if (-not [IO.Path]::IsPathRooted($rel) -and -not $rel.StartsWith('..')) { $exclude += ":(exclude)$($rel -replace '\\', '/')" }
    }
    $found = [System.Collections.Generic.HashSet[string]]::new([StringComparer]::Ordinal)
    $failed = $null
    for ($c = 0; $c -lt $names.Count -and -not $failed; $c += 50) {
        $chunk = @($names[$c..([Math]::Min($c + 49, $names.Count - 1))])
        $gitArgs = @('-C', $codeDir, 'grep', '-F', '-w', '-I', '-o', '-h') + @($chunk | ForEach-Object { '-e'; $_ }) + @('--') + $exclude
        try { $lines = @(& git @gitArgs 2>&1 | ForEach-Object { [string] $_ }); $code = $LASTEXITCODE }
        catch { $lines = @($_.Exception.Message); $code = 2 }
        if ($code -gt 1) { $failed = (@($lines | Where-Object { $_.Trim() }) | Select-Object -Last 1) ; break }
        foreach ($l in $lines) { [void] $found.Add($l.Trim()) }
    }
    if ($failed) {
        $out.Add([pscustomobject]@{ level = 'warning'; where = $PlanName
            message = "the names the tasks cite as references were not checked: git grep failed in ${codeDir}: $failed" })
    }
    else {
        foreach ($n in $names) {
            if ($found.Contains($n)) { continue }
            $null = & git -C $codeDir grep -q -F -w -I -e $n -- @exclude 2>&1
            if ($LASTEXITCODE -ne 0) { $missing[$n] = 'name' }
        }
    }

    # In the order the plan cites them.
    foreach ($r in $refs) {
        if (-not $missing.ContainsKey($r.name)) { continue }
        $what = if ($missing[$r.name] -eq 'path') { "$($r.name), which does not exist in $codeDir" }
                else { "``$($r.name)``, which git grep -F -w finds nowhere in $codeDir" }
        $out.Add([pscustomobject]@{ level = 'warning'; where = "$PlanName line $($r.line)"
            message = "task $($r.id) cites $what (fine only if an earlier task creates it)" })
    }
    return @($out)
}

function Test-PlanLint {
    <#
        Checks a plan mechanically, with no model involved, for the mistakes that otherwise
        surface hours into an unattended run: a ledger row with no task section, a section
        with no ledger row, a task with no "Done when", two sections under the same
        `### <id>` heading, a sequence naming a target the plan does not have, an unticked
        task the sequence never reaches, a gate whose directory does not exist, and (as
        warnings) the functions and files a task cites as its reference that the code does
        not have.

        It reads only the markers phasekit itself reads - `### <id>` headings, `- [ ] <id>`
        ledger rows, the PROMPTS blocks, phasekit.json - so it works the same for a plan
        written in any language. The labels a section must contain are configurable
        (planSections), and so is the one that introduces its references
        (planReferenceLabel).

        Returns findings: level (error or warning), where, message. Errors are what would
        break or mislead a run; warnings are worth a look.
    #>
    param([Parameter(Mandatory)] $Config)

    $out = [System.Collections.Generic.List[object]]::new()
    $add = { param($level, $where, $message) $out.Add([pscustomobject]@{ level = $level; where = $where; message = $message }) }
    $planName = Split-Path -Leaf $Config.plan

    if (-not (Test-Path -LiteralPath $Config.plan)) { & $add 'error' $planName "the plan file does not exist: $($Config.plan)"; return @($out) }
    if (-not (Test-Path -LiteralPath $Config.prompts)) { & $add 'error' (Split-Path -Leaf $Config.prompts) "the prompts file does not exist: $($Config.prompts)" }

    $lines = @(Get-Content -LiteralPath $Config.plan)
    $outline = Get-PlanOutline -PlanLines $lines

    # The same "### <id>" twice. Every reader keeps the first heading and never sees the
    # second, so a numbered chapter written before a task of the same number hands the task
    # the chapter's text - silently, until someone reads the prompt.
    $headings = [ordered]@{}
    $fence = $null
    for ($i = 0; $i -lt $lines.Count; $i++) {
        $nextFence = Step-MarkdownFence -Line $lines[$i] -Fence $fence
        $fenced = ($null -ne $fence) -or ($null -ne $nextFence)
        $fence = $nextFence
        if ($fenced) { continue }
        if ($lines[$i] -match '^###\s+(?<target>[A-Za-z0-9]+\.\d+)\s*[—–-]*\s*(?<title>.*?)\s*$') {
            $h = $Matches['target']
            if (-not $headings.Contains($h)) { $headings[$h] = [System.Collections.Generic.List[int]]::new() }
            $headings[$h].Add($i + 1)
        }
    }
    foreach ($h in $headings.Keys) {
        $at = $headings[$h]
        if ($at.Count -lt 2) { continue }
        & $add 'error' "$planName line $($at[1])" ("### $h is the heading of $($at.Count) sections (lines $($at -join ', ')): " +
            "only the first is read, so task $h would get the text of line $($at[0]). Renumber the others")
    }

    # The ledger: every "- [ ] <id> ..." / "- [x] <id> ..." row.
    $ledger = [ordered]@{}
    $fence = $null
    for ($i = 0; $i -lt $lines.Count; $i++) {
        $nextFence = Step-MarkdownFence -Line $lines[$i] -Fence $fence
        $fenced = ($null -ne $fence) -or ($null -ne $nextFence)
        $fence = $nextFence
        if ($fenced) { continue }
        if ($lines[$i] -match '^\s*- \[( |x|X)\]\s+(?<id>[A-Za-z0-9]+\.\d+)\b') {
            $id = $Matches['id']
            $ticked = $Matches[1] -ne ' '
            if ($ledger.Contains($id)) { & $add 'error' "$planName line $($i + 1)" "ledger row $id appears twice" }
            else { $ledger[$id] = $ticked }
        }
    }
    if ($ledger.Count -eq 0) { & $add 'error' $planName 'no ledger rows ("- [ ] <id> <title>"): nothing records what is done' }

    foreach ($id in $ledger.Keys) {
        if (-not $outline.targets.ContainsKey($id)) {
            & $add 'error' $planName "ledger row $id has no task section (### $id - <title>): the agent would get no instructions"
        }
    }
    # A "### 1.1" heading is not always a task: plans number their own chapters the same
    # way ("### 1.1 The gates"). A section is a task when the ledger lists it. One the
    # ledger does not list but that carries the labels of a task is a task whose row was
    # forgotten; one that carries neither is just a chapter.
    $labels = @($Config.planSections | Where-Object { $_ })
    $hasLabel = {
        param($body, $label)
        $pattern = '(?i)^\s*(?:\*\*|__|#+\s*)?\s*' + [regex]::Escape($label) + '\b'
        return [bool] (@($body) | Where-Object { $_ -match $pattern })
    }
    foreach ($id in $outline.targets.Keys) {
        if ($ledger.Contains($id)) { continue }
        $body = @($outline.targets[$id].body)
        $looksLikeTask = $labels.Count -and @($labels | Where-Object { & $hasLabel $body $_ }).Count -eq $labels.Count
        if ($looksLikeTask) {
            & $add 'error' "$planName line $($outline.targets[$id].line + 1)" "task $id has no ledger row (- [ ] $id <title>): nothing would record it as done"
        }
    }

    # Every task must carry the configured labels, "Done when" above all.
    foreach ($id in $ledger.Keys) {
        if (-not $outline.targets.ContainsKey($id)) { continue }
        foreach ($label in $labels) {
            if (-not (& $hasLabel $outline.targets[$id].body $label)) {
                & $add 'error' "$planName line $($outline.targets[$id].line + 1)" "task $id has no '$label' section"
            }
        }
    }

    # What a task cites as its reference ("Reference: `Get-Foo`, `tools/x.ps1`") must exist:
    # a function renamed or a file moved since the plan was written sends the agent looking
    # for something that is not there. Warnings: a later task may be the one that creates it.
    foreach ($m in @(Get-PlanReferenceFindings -Config $Config -Outline $outline -TaskIds @($ledger.Keys) -PlanName $planName)) {
        $out.Add($m)
    }

    # The sequence.
    $seq = @()
    if ($Config.autoSequence -and @($Config.autoSequence).Count) {
        try { $seq = @(Get-AutoSequence -Config $Config) }
        catch { & $add 'error' 'phasekit.json' $_.Exception.Message }
    }
    else { & $add 'warning' 'phasekit.json' 'no autoSequence: `phasekit auto` has nothing to walk unless given -Targets' }

    $seen = @{}
    foreach ($s in $seq) {
        $t = $s.target
        if ($seen.ContainsKey($t)) { & $add 'error' 'phasekit.json' "autoSequence lists $t twice"; continue }
        $seen[$t] = $true
        # A target is a task ("4.2") or a whole phase ("4"), which covers every 4.x row.
        $rows = @($ledger.Keys | Where-Object { $_ -eq $t -or $_ -like "$t.*" })
        if ($rows.Count -eq 0) { & $add 'error' 'phasekit.json' "autoSequence names $t, which has no ledger row in $planName" }
        if (Test-Path -LiteralPath $Config.prompts) {
            $block = Read-PhasePrompt -PromptsFile $Config.prompts -Phase $t
            if (-not $block -and $t -match '\.') { $block = Read-PhasePrompt -PromptsFile $Config.prompts -Phase 'task' }
            if (-not $block) { & $add 'warning' (Split-Path -Leaf $Config.prompts) "no prompt block for $t (neither '## Phase $t' nor a generic '## task'): it would get a bare pointer prompt" }
        }
    }
    if ($seq.Count) {
        foreach ($id in $ledger.Keys) {
            if ($ledger[$id]) { continue }
            $phase = $id -replace '\.\d+$', ''
            if (-not ($seen.ContainsKey($id) -or $seen.ContainsKey($phase))) {
                & $add 'error' 'phasekit.json' "task $id is not done and autoSequence never reaches it"
            }
        }
    }

    # Antigravity models need the agy CLI, found now rather than at the first target that
    # uses one.
    $tierModels = @()
    if ($Config.tiers) { $tierModels = @($Config.tiers.Values | ForEach-Object { ([string] $_) -replace '/.*$', '' }) }
    $models = @($Config.model) + @($Config.reviewModels) + @($seq | ForEach-Object { $_.model }) +
              @(@($Config.fixRounds) | ForEach-Object { ([string] $_) -replace '/.*$', '' }) +
              @(@($Config.limitFallback) | ForEach-Object { ([string] $_) -replace '/.*$', '' }) + $tierModels
    $agyModels = @($models | Where-Object { $_ -and (Get-AgentBackend ([string] $_)) -eq 'agy' } | Select-Object -Unique)
    if ($agyModels.Count -and -not (Get-AgyExecutable)) {
        & $add 'error' 'phasekit.json' ("$($agyModels -join ', ') need the Antigravity CLI (agy), which is not installed: " +
            'https://antigravity.google/docs/getting-started?tab=cli')
    }

    # The gates.
    $gates = @($Config.gates | Where-Object { $_ })
    if ($gates.Count -eq 0) { & $add 'warning' 'phasekit.json' 'no gates: nothing checks the work before a merge' }
    foreach ($g in $gates) {
        if (-not $g.name -or -not $g.run) { & $add 'error' 'phasekit.json' "a gate has no name or no run command: $($g | ConvertTo-Json -Compress)"; continue }
        if ($g.run -match '^\s*echo\s+replace me\s*$') { & $add 'error' 'phasekit.json' "gate '$($g.name)' is still the template's placeholder" }
        if ($g.cwd) {
            $dir = Join-Path $Config.configDir $g.cwd
            # A warning, not an error: in a new project the first task is often the one
            # that creates that directory.
            if (-not (Test-Path -LiteralPath $dir)) { & $add 'warning' 'phasekit.json' "gate '$($g.name)' runs in $($g.cwd), which does not exist yet" }
        }
    }
    return @($out)
}

function Test-ClaudeLogin {
    <#
        Whether claude is logged in under one account: `claude auth status` "exits with code
        0 if logged in, 1 if not" (https://code.claude.com/docs/en/cli-reference). Free: it
        asks no model anything. -ConfigDir empty: the account claude would use anyway.
    #>
    param([string] $ConfigDir)
    $saved = $env:CLAUDE_CONFIG_DIR
    try {
        if ($ConfigDir) { $env:CLAUDE_CONFIG_DIR = $ConfigDir }
        $null = & claude auth status 2>&1
        return ($LASTEXITCODE -eq 0)
    }
    catch { return $false }
    finally { $env:CLAUDE_CONFIG_DIR = $saved }
}

function Get-DoctorFindings {
    <#
        What `phasekit doctor` checks, and `phasekit auto` before it starts ("preflight"):
        everything a sequence needs that would otherwise be found only at the target that
        first uses it, hours into an unattended run. Every check is free of quota - no model
        is asked anything:

          - every model the run may use parses, and its CLI is installed;
          - every Claude account it may use is logged in (`claude auth status`);
          - every agy:<slug> is one `agy models` lists;
          - every gate's cwd exists, the plan lints, the git tree is clean.

        Findings are {level; where; message; fix}: 'error' refuses a start, 'warning' is
        printed and the sequence starts, 'info' only reports a check that passed (-Live).
        -SkipLint leaves the plan out, for auto, which has linted it already (lintBeforeAuto).
        -Live adds one tiny read-only Antigravity run with the reviewer's settings, which
        must be allowed one git command. It spends a little quota: never in auto, never in a
        test.
    #>
    param([Parameter(Mandatory)] $Config, [switch] $SkipLint, [switch] $Live)

    $out = [System.Collections.Generic.List[object]]::new()
    $add = { param($level, $where, $message, $fix) $out.Add([pscustomobject]@{ level = $level; where = $where; message = $message; fix = $fix }) }
    $specPattern = '^(agy:)?[\w.-]+(/[\w-]+)?$'

    $seq = @()
    try { $seq = @(Get-AutoSequence -Config $Config) }
    catch { & $add 'error' 'autoSequence' $_.Exception.Message 'phasekit lint   says what is wrong with the sequence' }

    # The models this run may use, and the setting that names each. A reviewer or an
    # arbiter that is switched off uses nothing, so its model is not asked for a login.
    $reviewOn = [bool] $Config.review -or [bool] @($seq | Where-Object { $_.review -eq $true }).Count
    $named = [System.Collections.Generic.List[object]]::new()
    $note = { param($key, $spec) if ($spec -and $spec -ne 'same') { $named.Add([pscustomobject]@{ key = $key; spec = [string] $spec }) } }
    & $note 'model' $Config.model
    if ($Config.tiers) { foreach ($k in @($Config.tiers.Keys)) { & $note "tiers.$k" $Config.tiers[$k] } }
    if ($reviewOn) { foreach ($m in @($Config.reviewModels)) { & $note 'reviewModel' $m } }
    if ($Config.arbiter) { & $note 'arbiterModel' $Config.arbiterModel }
    foreach ($m in @($Config.fixRounds)) { & $note 'fixRounds' $m }
    foreach ($m in @($Config.limitFallback)) { & $note 'limitFallback' $m }
    foreach ($s in $seq) { & $note "autoSequence $($s.target)" $s.model }

    $claudeModels = [System.Collections.Generic.List[object]]::new()
    $agyModels = [System.Collections.Generic.List[object]]::new()
    foreach ($m in $named) {
        if ($m.spec -notmatch $specPattern) {
            & $add 'error' $m.key "'$($m.spec)' is not a model name" 'write a model ("sonnet"), a model and effort ("opus/xhigh") or "agy:<id>" (agy models lists the ids)'
            continue
        }
        if ((Get-AgentBackend $m.spec) -eq 'agy') { $agyModels.Add($m) } else { $claudeModels.Add($m) }
    }
    $list = { param($ms) (@($ms | ForEach-Object { $_.spec } | Select-Object -Unique) -join ', ') }

    # Claude: the CLI, then a login for every account the run may switch to.
    if ($claudeModels.Count) {
        if (-not (Get-Command claude -ErrorAction SilentlyContinue)) {
            & $add 'error' 'claude' "$(& $list $claudeModels) need the Claude Code CLI (claude), which is not on PATH" 'install it: https://code.claude.com/docs/en/setup'
        }
        else {
            $accounts = if ($Config.switchAccounts) { @(Get-ClaudeAccounts) } else { @() }
            if ($accounts.Count) {
                $bad = @($accounts | Where-Object { -not (Test-ClaudeLogin -ConfigDir $_.dir) })
                foreach ($a in $bad) {
                    $level = if ($bad.Count -eq $accounts.Count) { 'error' } else { 'warning' }
                    $then = if ($level -eq 'error') { 'and no other account is' } else { 'so the sequence will not switch to it' }
                    & $add $level "account $($a.name)" "is not logged in ($($a.dir)), $then" "`$env:CLAUDE_CONFIG_DIR = '$($a.dir)'; claude auth login"
                }
            }
            else {
                $a = Get-ActiveAccount
                $dir = if ($a.chosen) { $a.dir } else { '' }
                if (-not (Test-ClaudeLogin -ConfigDir $dir)) {
                    $fix = if ($a.chosen) { "`$env:CLAUDE_CONFIG_DIR = '$($a.dir)'; claude auth login" } else { 'claude auth login' }
                    & $add 'error' "account $($a.name)" "is not logged in, and $(& $list $claudeModels) run under it" $fix
                }
            }
        }

        # Two account directories that hold the same login share one allowance: switching
        # from one to the other gains nothing. Measured 2026-11-21: for hours main and b held
        # the same login, and both were recorded spent until the one reset.
        $seen = [ordered]@{}
        foreach ($a in @(Get-ClaudeAccounts)) {
            $login = Get-AccountLogin -Dir $a.dir
            if (-not $login) { continue }
            if ($seen.Contains($login)) { $seen[$login] = @($seen[$login]) + @($a) } else { $seen[$login] = @($a) }
        }
        foreach ($group in @($seen.Values | Where-Object { @($_).Count -gt 1 })) {
            $names = (@($group | ForEach-Object { $_.name })) -join ' and '
            & $add 'warning' "accounts $names" 'hold the same Claude login, so they share one allowance and switching between them gains nothing' "log one of them into its own subscription:  `$env:CLAUDE_CONFIG_DIR = '$(@($group)[-1].dir)'; claude auth login"
        }
    }

    # Antigravity: the CLI, then every slug against the models this account has.
    $agyExe = $null
    if ($agyModels.Count) {
        $agyExe = Get-AgyExecutable
        if (-not $agyExe) {
            & $add 'error' 'agy' "$(& $list $agyModels) need the Antigravity CLI (agy), which is not installed" 'install it: https://antigravity.google/docs/getting-started?tab=cli'
        }
        else {
            # The list, and whether agy's Google login still holds. `agy models` prints the
            # list either way; its own log says whether it logged in ("OAuth: authenticated
            # successfully as ..."), measured on agy 1.5.12, which takes --log-file before the
            # subcommand. Free, as the list is. An agy that does not know the flag is asked
            # for the list alone, and its login cannot be told.
            $agyLog = Join-Path ([IO.Path]::GetTempPath()) ('phasekit-agy-' + [guid]::NewGuid().ToString('N') + '.log')
            $lines = @(); $code = 0
            try { $lines = @(@() | & $agyExe --log-file $agyLog models 2>&1 | ForEach-Object { [string] $_ }); $code = $LASTEXITCODE }
            catch { $lines = @($_.Exception.Message); $code = 1 }
            $loginKnown = $true
            if ($code -ne 0 -and ($lines -join "`n") -match 'log-file') {
                $loginKnown = $false
                try { $lines = @(@() | & $agyExe models 2>&1 | ForEach-Object { [string] $_ }); $code = $LASTEXITCODE }
                catch { $lines = @($_.Exception.Message); $code = 1 }
            }
            $loggedIn = $false
            if (Test-Path -LiteralPath $agyLog) {
                try { $loggedIn = [bool] ((Get-Content -LiteralPath $agyLog -Raw) -match 'authenticated successfully') } catch { }
                Remove-Item -LiteralPath $agyLog -Force -ErrorAction SilentlyContinue
            }
            if ($code -eq 0 -and $loginKnown -and -not $loggedIn) {
                # An error when agy is all limitFallback has: a spent Claude allowance would
                # then have nowhere to go, and the run would wait for its reset.
                $fallbacks = @(@($Config.limitFallback) | Where-Object { $_ })
                $only = $fallbacks.Count -gt 0 -and @($fallbacks | Where-Object { (Get-AgentBackend $_) -ne 'agy' }).Count -eq 0
                $level = if ($only) { 'error' } else { 'warning' }
                $then = if ($only) { ', and agy is the only limitFallback' } else { '' }
                & $add $level 'agy' "is not logged in (its Google login is gone or expired), so $(& $list $agyModels) would fail$then" 'run  agy  in a terminal, then log in'
            }
            if ($code -ne 0) {
                & $add 'error' 'agy' "agy models failed (exit $code): $(@($lines | Where-Object { $_.Trim() }) | Select-Object -Last 1)" 'run  agy models  in a terminal: agy may need a login'
            }
            else {
                # One model per line, "<id><tab><label>", after a "Fetching..." line.
                $known = @{}
                foreach ($l in $lines) { $id = @($l.Trim() -split '\s+')[0]; if ($id) { $known[$id.ToLowerInvariant()] = $true } }
                foreach ($m in $agyModels) {
                    $slug = ($m.spec -replace '^(?i)agy:', '') -replace '/.*$', ''
                    if (-not $known.ContainsKey($slug.ToLowerInvariant())) {
                        & $add 'error' $m.key "'$($m.spec)': agy has no model '$slug'" 'agy models   lists the ids this account has; name one of those'
                    }
                }
            }
        }
    }

    # The gates, the plan, the tree.
    foreach ($g in @($Config.gates | Where-Object { $_ -and $_.cwd })) {
        if (-not (Test-Path -LiteralPath (Join-Path $Config.configDir $g.cwd))) {
            # A warning, as in lint: in a new project the first task often creates it.
            & $add 'warning' "gate '$($g.name)'" "runs in $($g.cwd), which does not exist" "create it, or correct the gate's cwd in phasekit.json"
        }
    }
    if (-not $SkipLint) {
        $lint = @(Test-PlanLint -Config $Config)
        foreach ($f in @($lint | Where-Object level -eq 'error')) { & $add 'error' $f.where $f.message 'phasekit lint   shows every finding; fix the plan' }
        $warnings = @($lint | Where-Object level -eq 'warning').Count
        if ($warnings) { & $add 'warning' 'the plan' "$warnings lint warning(s)" 'phasekit lint   shows them' }
    }
    $status = @(git -C $Config.codeDir status --porcelain 2>$null)
    if ($LASTEXITCODE -ne 0) {
        & $add 'error' 'git' "$($Config.codeDir) is not a git repository" 'git init, or point codeDir in phasekit.json at the repository'
    }
    elseif (@($status | Where-Object { $_ }).Count) {
        # A warning: auto resumes a target's own unfinished work, which is uncommitted by
        # nature, and a fresh target already refuses a dirty tree (requireCleanTree).
        & $add 'warning' 'git' "the tree has $(@($status | Where-Object { $_ }).Count) uncommitted change(s)" 'commit or stash them, unless they are the unfinished work of the target auto will resume'
    }

    if ($Live) {
        # One read-only Antigravity run, as the reviewer runs: plan mode, and one git
        # command, which the allow rule must let through. What no free check can see.
        $pick = @(@($agyModels | Where-Object key -eq 'reviewModel') + @($agyModels)) | Select-Object -First 1
        if (-not $pick -or -not $agyExe) {
            & $add 'info' '-Live' 'no agy: model in use, so there is no Antigravity run to try' ''
        }
        else {
            $prompt = (Get-AgyReadOnlyNote) + "`n`nThis is a check that you can run one git command. " +
                      'Run exactly  git log --oneline -1  and reply with its output and nothing else.'
            $claudeArgs = @('-p', $prompt, '--model', $pick.spec, '--effort', $Config.reviewEffort, '--output-format', 'stream-json', '--verbose',
                '--allowedTools', 'Read', 'Grep', 'Glob', 'Bash(git diff:*)', 'Bash(git log:*)', 'Bash(git show:*)', 'Bash(git status:*)', 'Bash(git blame:*)',
                '--disallowedTools', 'Edit', 'Write', 'NotebookEdit', 'WebFetch', 'WebSearch')
            $cmd = ConvertTo-AgentCommand -ClaudeArgs $claudeArgs -AllowCredits ([bool] $Config.agyCredits)
            $lines = @(); $code = 0
            Push-Location -LiteralPath $Config.codeDir
            try { $lines = @(& $cmd.exe @($cmd.args) 2>&1 | ForEach-Object { [string] $_ }); $code = $LASTEXITCODE }
            catch { $lines = @($_.Exception.Message); $code = 1 }
            finally { Pop-Location }
            $tail = $lines -join "`n"
            $response = ''
            foreach ($l in $lines) {
                $t = $l.Trim()
                if (-not $t.StartsWith('{')) { continue }
                try { $d = $t | ConvertFrom-Json } catch { continue }
                if ($d.PSObject.Properties['event'] -and $d.event -eq 'result' -and $d.result) { $response = [string] $d.result.response }
            }
            $denial = Get-AgyDenial -LogTail $tail
            $last = @($lines | Where-Object { $_.Trim() }) | Select-Object -Last 1
            if ($denial.denied) {
                & $add 'error' "-Live $($pick.spec)" "the read-only run was refused a command: $($denial.command)" 'agy --version: a new agy may read the allow rule differently (AgyReadOnlyRegex in lib/PhaseKit.ps1)'
            }
            elseif ($code -ne 0) { & $add 'error' "-Live $($pick.spec)" "the read-only run failed (exit $code): $last" 'run agy yourself with that model: it may need a login or quota' }
            elseif (-not $response.Trim()) { & $add 'error' "-Live $($pick.spec)" 'the read-only run ended with no answer' 'run agy yourself with that model and see what it says' }
            else { & $add 'info' "-Live $($pick.spec)" "a read-only run answered: $(@($response.Trim() -split "`r?`n")[0])" '' }
        }
    }
    return @($out)
}

function Get-DashboardFrame {
    <#
        Everything one screen of `phasekit dashboard` shows, read fresh.

        It is derived entirely from the repository, the plan and the log directory. The
        dashboard keeps no state of its own, which is the point: it is honest about a run
        it never saw start, about one that died without saying so, and about work done by
        hand between sequences - none of which a progress file written by the runner would
        have known about.
    #>
    param(
        [Parameter(Mandatory)] $Config,
        [string[]] $Targets,
        # How recently a log must have been written to for the run to count as alive. Long
        # enough to cover a slow gate, short enough that a killed process is not drawn as
        # work in progress.
        [int] $LiveMinutes = 6
    )

    $sequence = Get-AutoSequence -Config $Config -Targets $Targets
    $snapshot = New-RepoSnapshot -Config $Config
    $stats = Get-TargetLogStats -LogDir $Config.logDir
    $labels = Get-LedgerLabels -PlanLines $snapshot.planLines
    $outline = Get-PlanOutline -PlanLines $snapshot.planLines
    $now = Get-PhaseKitNow

    $rows = @()
    foreach ($item in $sequence) {
        $name = $item.target -replace '[^\w.-]', '_'
        $log = if ($stats.Contains($name)) { $stats[$name] } else { $null }
        $done = Test-TargetDone -Config $Config -Target $item.target -Snapshot $snapshot

        $branch = "$($Config.branchPrefix)$($item.target)"
        $carries = if ($snapshot.ahead.ContainsKey($branch)) { $snapshot.ahead[$branch] } else { 0 }

        $state = 'queued'
        if ($done) { $state = 'done' }
        elseif ($log -and ($now - $log.last).TotalMinutes -lt $LiveMinutes) { $state = 'running' }
        elseif ($carries -gt 0) { $state = 'merging' }
        elseif ($log) { $state = 'stalled' }

        # The ledger's own words first: they are the shortest, and they are what the
        # author chose to see in a list. The section heading is the fallback for a target
        # the ledger has not caught up with, which during a cycle is a normal state.
        $label = if ($labels.ContainsKey($item.target)) { $labels[$item.target] }
                 elseif ($outline.targets.ContainsKey($item.target)) { $outline.targets[$item.target].title }
                 else { '' }
        $about = if ($outline.targets.ContainsKey($item.target)) { $outline.targets[$item.target].summary } else { '' }

        # Resolved here rather than in the view, and resolved the same way the runner
        # resolves it: a sequence entry overrides the configured default, and nothing
        # else does. A dashboard that printed the config's model would be right about
        # the file and wrong about the target actually running.
        # The same choice the sequence will make: the entry's model, its tier, or autoTier.
        $chosen = Resolve-TargetModel -Config $Config -Item $item
        $model = $chosen.model
        $effort = $chosen.effort

        # Only for the row actually being worked on, and only from the tail of its log:
        # this runs on every dashboard refresh, and the answer is in the last few
        # requests. A queued target has no context and a finished one no longer has one.
        $context = 0
        if ($state -in @('running', 'stalled') -and $log -and $log.latestLog) {
            $context = (Get-LogSpend -LogPath $log.latestLog -TailLines 400).last
        }

        $rows += [pscustomobject]@{
            target   = $item.target
            label    = $label
            about    = $about
            model    = $model
            effort   = $effort
            context  = $context
            custom   = [bool] ($model -ne $Config.model -or $effort -ne $Config.effort)
            note     = $item.note
            state    = $state
            commits  = $carries
            attempts = $(if ($log) { $log.attempts } else { 0 })
            minutes  = $(if ($log) { $log.minutes } else { $null })
            latest   = $(if ($log) { $log.latest } else { $null })
            first    = $(if ($log) { $log.first } else { $null })
            last     = $(if ($log) { $log.last } else { $null })
        }
    }

    $doneRows = @($rows | Where-Object { $_.state -eq 'done' })
    $remaining = $rows.Count - $doneRows.Count

    # Only logs belonging to THIS sequence set the clock. A log directory outlives the
    # cycle that filled it, and dating the run from a previous cycle's first target would
    # report a pace nobody is working at.
    $starts = @($rows | Where-Object { $null -ne $_.first } | ForEach-Object { $_.first })
    $started = if ($starts.Count -gt 0) { @($starts | Sort-Object)[0] } else { $null }
    $elapsed = if ($started) { ($now - $started).TotalMinutes } else { $null }

    $samples = @($doneRows | Where-Object { $null -ne $_.minutes } | ForEach-Object { [double] $_.minutes })
    $pace = Get-RunPace -TargetMinutes $samples -ElapsedMinutes $elapsed -Finished $doneRows.Count -Remaining $remaining

    # Phases, in the order the sequence first reaches them. The part before the first dot
    # is what `phasekit run <phase>` already treats as a phase, so this grouping is the
    # tool's own and not a second idea of what a target name means.
    $phases = [ordered]@{}
    foreach ($row in $rows) {
        $key = ($row.target -split '\.')[0]
        if (-not $phases.Contains($key)) {
            $title = if ($outline.phases.ContainsKey($key)) { $outline.phases[$key] } else { '' }
            $phases[$key] = [pscustomobject]@{ phase = $key; title = $title; total = 0; done = 0 }
        }
        $phases[$key].total++
        if ($row.state -eq 'done') { $phases[$key].done++ }
    }

    # Whether a runner is actually there. Everything else on the dashboard is inferred
    # from files that outlive the process, so without this a sequence killed an hour ago
    # and one merely between targets draw exactly the same.
    $runner = Get-RunnerState -Config $Config

    $stopFile = Join-Path $Config.logDir 'auto-stopped.txt'
    $doneFile = Join-Path $Config.logDir 'auto-finished.txt'
    $activity = @($rows | Where-Object { $null -ne $_.last } | ForEach-Object { $_.last } | Sort-Object -Descending)

    $stop = $null
    if (Test-Path $stopFile) {
        $marker = Get-Item -LiteralPath $stopFile
        # A stop marker is only cleared when the next sequence starts. Answering a stopped
        # run by hand - a reply, a merge - leaves it behind, and a dashboard that shouted
        # about it would be raising an alarm the owner has already dealt with. Work carried
        # on after it was written is the evidence that they did.
        $stale = ($activity.Count -gt 0 -and $activity[0] -gt $marker.LastWriteTime)
        $stop = [pscustomobject]@{
            when  = $marker.LastWriteTime
            stale = $stale
            text  = @(Get-Content -LiteralPath $stopFile -ErrorAction SilentlyContinue)
        }
    }

    # The allowance-aware estimate. It reads every log (cached), so a failure here must
    # never cost the rest of the dashboard.
    $forecast = $null
    if ($remaining -gt 0) {
        try {
            $history = Get-UsageHistory -LogDir $Config.logDir
            $elsewhere = if (@($Config.limitFallback | Where-Object { $_ }).Count -gt 0) { 'fallback' }
                         elseif ($Config.switchAccounts -and $null -ne (Select-FreeAccount -Exclude '')) { 'account' }
                         else { 'none' }
            $forecast = Get-CompletionForecast -Frame ([pscustomobject]@{ rows = $rows }) -History $history -Elsewhere $elsewhere
        } catch { $forecast = $null }
    }

    return [pscustomobject]@{
        name      = Split-Path -Leaf $Config.codeDir
        now       = $now
        forecast  = $forecast
        rows      = $rows
        total     = $rows.Count
        doneCount = $doneRows.Count
        remaining = $remaining
        started   = $started
        elapsed   = $elapsed
        pace      = $pace
        phases    = @($phases.Values)
        stop      = $stop
        runner    = $runner
        outline   = $outline
        model     = $Config.model
        effort    = $Config.effort
        autoCompact = $Config.autoCompact
        logDir    = $Config.logDir
        finished  = (Test-Path $doneFile)
        live      = [bool] @($rows | Where-Object { $_.state -in @('running', 'merging') })
        # What the target in hand has used so far, and Claude's own word on each account.
        spend     = $(foreach ($r in @($rows | Where-Object { $_.state -in @('running', 'merging', 'stalled') } | Select-Object -First 1)) {
                        try { Get-TargetSpend -LogDir $Config.logDir -Target $r.target } catch { $null }
                    })
        readings  = $(try { Get-AccountReadings -LogDir $Config.logDir -Now $now } catch { @{} })
        account   = $(try { (Get-ActiveAccount).name } catch { '' })
    }
}
