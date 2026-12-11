<#
.SYNOPSIS
    Runs a pwsh-side gate in full, in part, or not at all, depending on what changed since main.

.DESCRIPTION
    During the Python port most tasks change only src/phasekit, a contract test file or two
    and the plan. Measured on 2026-11-21 (tasks 3.2-3.10): the pwsh suite took about 3.5
    minutes and the contract with --impl pwsh about 9, out of about 14 for all the gates,
    on changes that cannot reach the pwsh implementation. This script compares the working
    tree (committed and not, untracked files included) with the point where the branch left
    main:

    pwsh-suite     runs tools/run-tests.ps1 when a changed file falls under the "paths" of the
                   "pwsh suite" gate in phasekit.json (bin/, lib/, tools/, tests/ outside
                   tests/contract/, phasekit.json). Otherwise it skips. Since PLAN.md 1.17
                   phasekit applies those paths itself and skips the gate before this runs;
                   this mode keeps no rule of its own and applies them, with lib/PhaseKit.ps1's
                   own functions, only for a phasekit older than that, which ignores "paths":
                   the stable installation that drives this repository's sequence. Once it
                   understands them, the gate can run tools/run-tests.ps1 and this mode can go.
    contract-pwsh  runs the whole contract with --impl pwsh when bin/, lib/, tools/, the
                   fakes, pyproject.toml, or anything under tests/contract/ other than a
                   test_*.py file or ported.txt changed. Otherwise it runs only the changed
                   test_*.py files, so a test a port task edits still holds on pwsh. With
                   none changed it skips.

    On main itself, outside a git repository, or with PHASEKIT_FULL_GATES=1, every gate runs
    in full.

.EXAMPLE
    pwsh -NoProfile -File tools/gate-select.ps1 -Gate contract-pwsh
#>
param(
    [Parameter(Mandatory)]
    [ValidateSet('pwsh-suite', 'contract-pwsh')]
    [string] $Gate,

    # The repository to check; the one this script lives in by default.
    [string] $Root = (Split-Path -Parent $PSScriptRoot),

    # Say what would run, and run nothing.
    [switch] $DryRun
)

$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $Root

function Get-ChangedFiles {
    <# The files changed since the branch left main, or $null for "run everything". #>
    if ($env:PHASEKIT_FULL_GATES -eq '1') { return $null }
    $branch = git rev-parse --abbrev-ref HEAD 2>$null
    if ($LASTEXITCODE -ne 0 -or $branch -eq 'main') { return $null }
    $base = git merge-base main HEAD 2>$null
    if ($LASTEXITCODE -ne 0 -or -not $base) { return $null }
    # --no-renames: a file moved out of bin/ changed bin/ as much as one moved in.
    $tracked = @(git diff --name-only --no-renames $base)
    if ($LASTEXITCODE -ne 0) { return $null }
    $untracked = @(git ls-files --others --exclude-standard)
    if ($LASTEXITCODE -ne 0) { return $null }
    # The comma keeps an empty list a list: "nothing changed" is not "run everything".
    return , @(@($tracked) + @($untracked) | Where-Object { $_ } |
               ForEach-Object { $_ -replace '\\', '/' } | Sort-Object -Unique)
}

function Invoke-Contract {
    param([string[]] $Files)
    if ($DryRun) { Write-Host ("would run: contract --impl pwsh on {0}" -f ($Files -join ' ')); exit 0 }
    uv run --extra dev python tools/contract-coverage.py
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    uv run --extra dev python -m pytest -q -n auto @Files --impl pwsh
    exit $LASTEXITCODE
}

$changed = Get-ChangedFiles
$code = '^(bin|lib|tools)/'

if ($Gate -eq 'pwsh-suite') {
    $run = $null -eq $changed
    if (-not $run) {
        # The rule is the gate's "paths" (see the description). No such gate, one without paths,
        # or a config that cannot be read: run the suite, as phasekit would.
        try {
            . (Join-Path $PSScriptRoot '..' 'lib' 'PhaseKit.ps1')
            $suite = @((Get-PhaseKitConfig -Path (Join-Path $Root 'phasekit.json')).gates |
                       Where-Object { $_ -and $_.name -eq 'pwsh suite' })
            $paths = if ($suite.Count -gt 0) { @(Get-GatePaths -Gate $suite[0]) } else { @() }
            $run = $paths.Count -eq 0 -or (Test-GatePathsChanged -Paths $paths -Files $changed)
        }
        catch { $run = $true }
    }
    if ($run) {
        if ($DryRun) { Write-Host 'would run: pwsh suite'; exit 0 }
        pwsh -NoProfile -File tools/run-tests.ps1
        exit $LASTEXITCODE
    }
    Write-Host 'pwsh suite skipped: nothing the pwsh implementation or its tests use changed since main.'
    exit 0
}

# contract-pwsh
$full = $null -eq $changed -or @($changed | Where-Object {
        $_ -match $code -or
        $_ -match '^tests/(fakes|fake-agy|fake-claude)/' -or
        $_ -eq 'tests/use-fakes.ps1' -or
        $_ -eq 'pyproject.toml' -or
        ($_ -match '^tests/contract/' -and $_ -notmatch '^tests/contract/test_[^/]+\.py$' -and
         $_ -ne 'tests/contract/ported.txt') }).Count -gt 0
if ($full) { Invoke-Contract -Files @('tests/contract') }

$tests = @($changed | Where-Object { $_ -match '^tests/contract/test_[^/]+\.py$' -and (Test-Path -LiteralPath $_) })
if ($tests.Count -gt 0) {
    Write-Host ("contract (pwsh) on the changed test files only: {0}" -f ($tests -join ', '))
    Invoke-Contract -Files $tests
}
Write-Host 'contract (pwsh) skipped: neither the pwsh implementation nor a contract test changed since main.'
exit 0
