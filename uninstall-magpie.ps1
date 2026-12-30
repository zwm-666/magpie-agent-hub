[CmdletBinding()]
param([string]$Magpie = 'magpie', [switch]$Apply)
$ErrorActionPreference = 'Stop'
if (-not $Apply) {
    Write-Host 'Preview: magpie library mcp rm magpie-agent-hub'
    Write-Host 'Add -Apply to remove only this MCP entry. Source files and local grants are retained.'
    exit 0
}
& $Magpie library mcp rm magpie-agent-hub
if ($LASTEXITCODE -ne 0) { throw 'Magpie MCP removal failed.' }
