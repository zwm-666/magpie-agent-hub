[CmdletBinding()]
param([string]$Python = 'python', [string]$Magpie = 'magpie', [switch]$Apply)
$ErrorActionPreference = 'Stop'
$pythonPath = (Get-Command $Python -CommandType Application -ErrorAction Stop | Select-Object -First 1).Source
$magpiePath = (Get-Command $Magpie -CommandType Application -ErrorAction Stop | Select-Object -First 1).Source
$entry = Join-Path $PSScriptRoot 'run.py'
$arguments = @('library', 'mcp', 'add', 'magpie-agent-hub', $pythonPath, 'agents=none', 'timeout=120', 'call-timeout=90', '--local', '--', $entry, 'mcp')
Write-Host 'Local MCP registration; no model provider or account settings will change.'
Write-Host ('Executable: ' + $magpiePath)
Write-Host ('Arguments: ' + ($arguments | ConvertTo-Json -Compress))
if (-not $Apply) {
    Write-Host 'Preview only. Add -Apply to register. Then enable this MCP only for intended agents in Magpie Library.'
    exit 0
}
& $magpiePath @arguments
if ($LASTEXITCODE -ne 0) { throw 'Magpie MCP registration failed. Inspect the output above.' }
& $magpiePath library mcp show magpie-agent-hub
