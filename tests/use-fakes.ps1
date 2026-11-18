<#
    Which fake CLIs a test puts on PATH. Dot-source it, then use $fakeClaude (the folder with
    the fake claude) and $fakeAgy (the folder with the fake agy).

    PK_FAKES picks the set (tests/README.md):
      unset, or pwsh   tests/fake-claude and tests/fake-agy, the pwsh fakes
      python           tests/fakes, the Python fakes (both CLIs in one folder)
#>
switch ($env:PK_FAKES) {
    { -not $_ -or $_ -eq 'pwsh' } {
        $fakeClaude = Join-Path $PSScriptRoot 'fake-claude'
        $fakeAgy = Join-Path $PSScriptRoot 'fake-agy'
    }
    'python' {
        $fakeClaude = Join-Path $PSScriptRoot 'fakes'
        $fakeAgy = $fakeClaude
    }
    default { throw "PK_FAKES must be 'pwsh' or 'python', not '$($env:PK_FAKES)'." }
}
