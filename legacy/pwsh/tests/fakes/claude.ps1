<#
    Runs the Python fake claude (claude.py) for a pwsh caller. pwsh prefers a .ps1 to a .cmd in the
    same folder, and passes arguments to python exactly (multi-line prompts, quotes and
    all), which it does not do for a .cmd. PK_PYTHON picks the interpreter. See tests/README.md.
#>
$py = if ($env:PK_PYTHON) { $env:PK_PYTHON } elseif ($IsWindows) { 'python' } else { 'python3' }
& $py (Join-Path $PSScriptRoot 'claude.py') @args
exit $LASTEXITCODE
