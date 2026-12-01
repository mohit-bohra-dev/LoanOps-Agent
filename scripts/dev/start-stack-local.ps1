#Requires -Version 5.1
<#
.SYNOPSIS
  Start local LoanOps stack: GraphDB, MCP, Agent API, Web UI.

.DESCRIPTION
  Local-only. No AWS SSO, no PennyMac M2M / API probe.
  Idempotent-ish: skips ports already listening.

  From repo root:
    .\scripts\dev\start-stack-local.ps1
    .\scripts\dev\start-stack-local.ps1 -NoUi
    .\scripts\dev\start-stack-local.ps1 -SkipGraphDb -SkipMcp

.NOTES
  Full stack (SSO + M2M): .\scripts\dev\start-stack.ps1
  GraphDB helper: D:\Users\v-mbohra\tools\start-graphdb.cmd (override -GraphDbStartCmd)
#>
[CmdletBinding()]
param(
    [string]$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path,
    [string]$GraphDbStartCmd = "D:\Users\v-mbohra\tools\start-graphdb.cmd",
    [switch]$SkipGraphDb,
    [switch]$SkipMcp,
    [switch]$SkipAgent,
    [switch]$NoUi,
    [int]$WaitTimeoutSec = 120
)

$ErrorActionPreference = "Stop"
Set-Location $RepoRoot

function Test-PortOpen([int]$Port) {
    try {
        return (Test-NetConnection -ComputerName "127.0.0.1" -Port $Port -WarningAction SilentlyContinue).TcpTestSucceeded
    }
    catch {
        return $false
    }
}

function Start-LoggedProcess {
    param(
        [string]$Name,
        [string]$FilePath,
        [string[]]$ArgumentList,
        [string]$LogName
    )
    $logDir = Join-Path $RepoRoot "out\stack-logs"
    New-Item -ItemType Directory -Force -Path $logDir | Out-Null
    $outLog = Join-Path $logDir "$LogName.out.log"
    $errLog = Join-Path $logDir "$LogName.err.log"
    $p = Start-Process -FilePath $FilePath -ArgumentList $ArgumentList `
        -WorkingDirectory $RepoRoot -PassThru -WindowStyle Hidden `
        -RedirectStandardOutput $outLog -RedirectStandardError $errLog
    Write-Output "  started $Name pid=$($p.Id) logs=$logDir\$LogName.*.log"
    return $p
}

Write-Output "=== LoanOps start-stack-local (root=$RepoRoot) ==="

# 1) GraphDB
if (-not $SkipGraphDb) {
    if (Test-PortOpen 7200) {
        Write-Output "[1/4] GraphDB already on :7200"
    }
    elseif (Test-Path $GraphDbStartCmd) {
        Write-Output "[1/4] starting GraphDB via $GraphDbStartCmd"
        cmd /c "`"$GraphDbStartCmd`""
    }
    else {
        Write-Warning "[1/4] GraphDB start cmd missing: $GraphDbStartCmd (SPARQL/EAKG will be down)"
    }
}
else {
    Write-Output "[1/4] GraphDB skipped"
}

# 2) MCP :8001
$uv = (Get-Command uv -ErrorAction Stop).Source
if (-not $SkipMcp) {
    if (Test-PortOpen 8001) {
        Write-Output "[2/4] MCP already on :8001"
    }
    else {
        Write-Output "[2/4] starting MCP :8001"
        Start-LoggedProcess -Name "mcp" -FilePath $uv -ArgumentList @("run", "python", "-m", "packages.mcp_server") -LogName "mcp" | Out-Null
    }
}
else {
    Write-Output "[2/4] MCP skipped"
}

# 3) Agent API :8000
if (-not $SkipAgent) {
    if (Test-PortOpen 8000) {
        Write-Output "[3/4] Agent API already on :8000"
    }
    else {
        Write-Output "[3/4] starting Agent API :8000"
        # python -m uvicorn: `uv run uvicorn` fails under Start-Process redirect ("canonicalize script path").
        Start-LoggedProcess -Name "agent" -FilePath $uv `
            -ArgumentList @("run", "python", "-m", "uvicorn", "apps.agent_api.main:app", "--host", "127.0.0.1", "--port", "8000") `
            -LogName "agent" | Out-Null
    }
}
else {
    Write-Output "[3/4] Agent skipped"
}

# 4) Web UI
if (-not $NoUi) {
    if (Test-PortOpen 5173) {
        Write-Output "[4/4] Web UI already on :5173"
    }
    else {
        Write-Output "[4/4] starting Vite :5173"
        # Prefer npm.cmd: Get-Command npm resolves to npm.ps1, which Start-Process cannot launch.
        $npm = (Get-Command npm.cmd -ErrorAction Stop).Source
        # Bind 127.0.0.1 so stack_ops (IPv4) sees the port; Vite default can be ::1-only on Windows.
        Start-LoggedProcess -Name "web_ui" -FilePath $npm `
            -ArgumentList @("--prefix", "apps/web_ui", "run", "dev", "--", "--host", "127.0.0.1") `
            -LogName "web_ui" | Out-Null
    }
}
else {
    Write-Output "[4/4] UI skipped"
}

Write-Output "Waiting for ports (timeout ${WaitTimeoutSec}s)..."
& $uv run python (Join-Path $RepoRoot "scripts\dev\stack_ops.py") wait --timeout $WaitTimeoutSec `
    --services postgres graphdb mcp agent_api
if ($LASTEXITCODE -ne 0) {
    Write-Warning "Some core ports not ready - run: uv run python scripts/dev/stack_ops.py status"
}

Write-Output ""
Write-Output "=== status ==="
& $uv run python (Join-Path $RepoRoot "scripts\dev\stack_ops.py") status
Write-Output ""
Write-Output "UI http://localhost:5173/  Agent http://127.0.0.1:8000/health  GraphDB http://localhost:7200/"
Write-Output "Stop: .\scripts\dev\stop-stack.ps1"
