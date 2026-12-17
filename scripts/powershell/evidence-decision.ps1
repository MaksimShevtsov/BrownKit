#!/usr/bin/env pwsh
$ErrorActionPreference = 'Stop'
$script = Join-Path (Join-Path (Join-Path $PSScriptRoot '..') 'python') 'evidence_decision.py'
# Python 3.9+: python3, else the Windows launcher (py -3), else python.
# Each candidate must run a version check: on Windows, python3 and python
# can be Microsoft Store stubs that run nothing.
$python = $null
foreach ($candidate in @(@('python3'), @('py', '-3'), @('python'))) {
    if (-not (Get-Command $candidate[0] -ErrorAction SilentlyContinue)) { continue }
    $pre = @($candidate | Select-Object -Skip 1)
    # Windows PowerShell 5.1 turns a native command's stderr into a
    # terminating error under 'Stop'; a candidate that fails is skipped.
    try {
        & $candidate[0] @pre -c 'import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)' 2>$null
    } catch { continue }
    if ($LASTEXITCODE -eq 0) { $python = $candidate; break }
}
if (-not $python) {
    [Console]::Error.WriteLine('BrownKit needs Python 3.9 or later: none of python3, py -3 or python works.')
    exit 127
}
$pre = @($python | Select-Object -Skip 1)
& $python[0] @pre $script @args
exit $LASTEXITCODE
