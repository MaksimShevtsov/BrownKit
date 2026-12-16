#!/usr/bin/env pwsh
$ErrorActionPreference = 'Stop'
$script = Join-Path (Join-Path (Join-Path $PSScriptRoot '..') 'python') 'evidence_decision.py'
& python3 $script @args
exit $LASTEXITCODE
