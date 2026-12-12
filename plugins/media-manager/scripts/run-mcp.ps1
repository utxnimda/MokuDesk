[CmdletBinding()]
param(
    [string]$WorkspaceRoot,
    [string]$Python
)

$ErrorActionPreference = "Stop"
$plugin = Split-Path -Parent $PSScriptRoot
. (Join-Path $PSScriptRoot "lib/workspace.ps1")
$interpreter = Get-MediaManagerPython -RepositoryRoot $plugin -Python $Python
$server = Join-Path $plugin "integrations/mcp/server.py"
$serverArgs = @()
if ($WorkspaceRoot) { $serverArgs += @("--workspace", $WorkspaceRoot) }
# Keep the native child's UTF-8 JSON-lines stream intact for the MCP client.
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
& $interpreter -X utf8 $server @serverArgs
exit $LASTEXITCODE
