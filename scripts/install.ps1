#Requires -Version 5.1
<#
.SYNOPSIS
  Install REA Book on Windows (CLI + interactive agent selection).

.EXAMPLE
  .\scripts\install.ps1
  irm https://raw.githubusercontent.com/asimawdah/rea-book/main/scripts/bootstrap.ps1 | iex
#>
param(
    [switch]$Dev,
    [switch]$Yes,
    [switch]$Interactive,
    [string]$Agents = "",
    [ValidateSet("project", "global", "both")]
    [string]$Scope = "project",
    [switch]$BinLink,
    [switch]$PipGit,
    [switch]$PrintMcp
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
$Venv = Join-Path $Root ".venv"
$Py = if ($env:PYTHON) { $env:PYTHON } else { "python" }
$ManifestPath = Join-Path $Root "agents\manifest.json"

function Get-ReaBookExe {
    $cmd = Join-Path $Venv "Scripts\rea-book.exe"
    if (Test-Path $cmd) { return $cmd }
    return Join-Path $Venv "Scripts\rea-book.cmd"
}

function Ensure-Venv {
    if (-not (Test-Path $Venv)) {
        Write-Host "Creating venv at $Venv"
        & $Py -m venv $Venv
    }
    & (Join-Path $Venv "Scripts\python.exe") -m pip install -U pip wheel | Out-Null
}

function Install-Package {
    Ensure-Venv
    $pip = Join-Path $Venv "Scripts\pip.exe"
    if ($Dev) {
        & $pip install -e "${Root}[dev]"
    } else {
        & $pip install -e $Root
    }
}

function Install-PipGit {
    $pipRoot = if ($env:REA_BOOK_INSTALL_DIR) { $env:REA_BOOK_INSTALL_DIR } else { Join-Path $env:USERPROFILE ".local\share\rea-book" }
    $venv = Join-Path $pipRoot "venv"
    if (-not (Test-Path $venv)) { & $Py -m venv $venv }
    $url = if ($env:REA_BOOK_PIP_URL) { $env:REA_BOOK_PIP_URL } else { "https://github.com/asimawdah/rea-book.git" }
    $rev = if ($env:REA_BOOK_PIP_REV) { $env:REA_BOOK_PIP_REV } else { "main" }
    $spec = "git+$url@$rev"
    & (Join-Path $venv "Scripts\pip.exe") install $spec
    return Join-Path $venv "Scripts\rea-book.exe"
}

function Merge-Mcp {
    param([string]$ConfigFile, [string]$Command, [string]$Format = "cursor")
    $merge = Join-Path $Root "scripts\merge_mcp.py"
    & (Join-Path $Venv "Scripts\python.exe") $merge $ConfigFile --command $Command --format $Format
}

function Expand-UserPath {
    param([string]$Path)
    if ($Path.StartsWith("~/")) { return Join-Path $env:USERPROFILE $Path.Substring(2) }
    if ($Path.StartsWith("~\")) { return Join-Path $env:USERPROFILE $Path.Substring(2) }
    return $Path
}

function Install-AgentScope {
    param([string]$AgentId, [string]$AgentScope, [string]$ReaBookCmd)
    $manifest = Get-Content $ManifestPath -Raw | ConvertFrom-Json
    $agent = $manifest.agents | Where-Object { $_.id -eq $AgentId } | Select-Object -First 1
    if (-not $agent) { throw "Unknown agent: $AgentId" }
    $cfg = $agent.scopes.$AgentScope
    if (-not $cfg) { throw "No scope $AgentScope for $AgentId" }
    $skillSrc = Join-Path $Root "agents\skills\rea-book"
    $cmdSrc = Join-Path $Root "agents\commands\rea-book.md"

    function Copy-Tree($src, $dest) {
        $destParent = Split-Path $dest -Parent
        if (-not (Test-Path $destParent)) { New-Item -ItemType Directory -Path $destParent -Force | Out-Null }
        if (Test-Path $dest) { Remove-Item -Recurse -Force $dest }
        Copy-Item -Path $src -Destination $dest -Recurse -Force
        Write-Host "Copied $dest"
    }

    if ($cfg.skill_dir) {
        $dest = if ($cfg.skill_dir.StartsWith("~")) { Expand-UserPath $cfg.skill_dir } else { Join-Path $Root ($cfg.skill_dir -replace "/", "\") }
        Copy-Tree $skillSrc $dest
    }
    if ($cfg.command_file) {
        $dest = if ($cfg.command_file.StartsWith("~")) { Expand-UserPath $cfg.command_file } else { Join-Path $Root ($cfg.command_file -replace "/", "\") }
        $destDir = Split-Path $dest -Parent
        if (-not (Test-Path $destDir)) { New-Item -ItemType Directory -Path $destDir -Force | Out-Null }
        Copy-Item $cmdSrc $dest -Force
        Write-Host "Copied $dest"
    }
    if ($cfg.mcp -and $cfg.mcp.file) {
        $mcpPath = if ($cfg.mcp.file.StartsWith("~")) { Expand-UserPath $cfg.mcp.file } else { Join-Path $Root ($cfg.mcp.file -replace "/", "\") }
        Merge-Mcp -ConfigFile $mcpPath -Command $ReaBookCmd -Format $cfg.mcp.format
    }
}

function Show-AgentMenu {
    $manifest = Get-Content $ManifestPath -Raw | ConvertFrom-Json
    Write-Host ""
    Write-Host "REA Book - choose AI agents (like: npx skills add ...)"
    Write-Host ""
    $i = 1
    foreach ($a in $manifest.agents) {
        Write-Host ("  {0,2}) {1,-14}  {2}" -f $i, "$($a.label) ($($a.id))", $a.description)
        $i++
    }
    Write-Host ""
    Write-Host "  a) All agents"
    Write-Host "  s) Skip (CLI only)"
    Write-Host ""
}

function Invoke-AgentWizard {
    param([string]$ReaBookCmd)
    Show-AgentMenu
    $pick = Read-Host "Select agents [1,2 / ids / a / s]"
    if ([string]::IsNullOrWhiteSpace($pick) -or $pick -eq "s") { return }
    $manifest = Get-Content $ManifestPath -Raw | ConvertFrom-Json
    $ids = @()
    if ($pick -eq "a") {
        $ids = @($manifest.agents.id)
    } else {
        foreach ($part in ($pick -split ",")) {
            $part = $part.Trim()
            if ($part -match '^\d+$') {
                $idx = [int]$part - 1
                if ($idx -ge 0 -and $idx -lt $manifest.agents.Count) { $ids += $manifest.agents[$idx].id }
            } else { $ids += $part }
        }
    }
    if ($ids.Count -eq 0) { return }
    Write-Host ""
    Write-Host "Install scope:"
    Write-Host "  1) This project only"
    Write-Host "  2) Global (all projects)"
    Write-Host "  3) Both"
    $scopePick = Read-Host "Choice [1]"
    $agentScope = "project"
    switch ($scopePick) {
        "2" { $agentScope = "global" }
        "3" { $agentScope = "both" }
    }
    foreach ($aid in $ids) {
        Write-Host "`n==> $aid"
        if ($agentScope -eq "project" -or $agentScope -eq "both") { Install-AgentScope $aid "project" $ReaBookCmd }
        if ($agentScope -eq "global" -or $agentScope -eq "both") { Install-AgentScope $aid "global" $ReaBookCmd }
    }
}

if ($PipGit) {
    $exe = Install-PipGit
} else {
    Install-Package
    $exe = Get-ReaBookExe
}

if ($PrintMcp) {
    $tmp = [System.IO.Path]::GetTempFileName()
    Merge-Mcp -ConfigFile $tmp -Command $exe -Format cursor
    Get-Content $tmp
    Remove-Item $tmp -Force
    exit 0
}

& $exe doctor 2>$null

if ($BinLink) {
    $binDir = Join-Path $env:USERPROFILE ".local\bin"
    New-Item -ItemType Directory -Path $binDir -Force | Out-Null
    $link = Join-Path $binDir "rea-book.cmd"
    @("@echo off`r`n""$exe"" %*") | Set-Content -Path $link -Encoding ASCII
    Write-Host "Wrote $link (add $binDir to PATH if needed)"
}

if ($Agents) {
    foreach ($aid in ($Agents -split ",")) {
        $aid = $aid.Trim()
        if ($Scope -eq "global" -or $Scope -eq "both") { Install-AgentScope $aid "global" $exe }
        if ($Scope -eq "project" -or $Scope -eq "both") { Install-AgentScope $aid "project" $exe }
    }
} elseif ($Interactive -or (-not $Yes -and [Environment]::UserInteractive)) {
    Invoke-AgentWizard -ReaBookCmd $exe
}

Write-Host ""
Write-Host "REA Book installed."
Write-Host "  CLI: $exe"
Write-Host "  Example: /rea-book make a new book based on C:\path\to\book.pdf"
Write-Host "  Docs: $(Join-Path $Root 'agents\README.md')"