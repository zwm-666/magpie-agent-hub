[CmdletBinding()]
param([string]$Python = 'python', [int]$Port = 0)
$ErrorActionPreference = 'Stop'
$entry = Join-Path $PSScriptRoot 'run.py'
& $Python $entry web --port $Port
if ($LASTEXITCODE -ne 0) { throw "Agent Hub exited: $LASTEXITCODE" }
