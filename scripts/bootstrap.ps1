#Requires -Version 5.1
<#
.EXAMPLE
  irm https://raw.githubusercontent.com/asimawdah/rea-book/main/scripts/bootstrap.ps1 | iex
#>
param(
    [string]$InstallDir = "",
    [string]$Branch = "main",
    [switch]$Dev,
    [switch]$BinLink,
    [string]$Agents = "",
    [switch]$Interactive
)

$ErrorActionPreference = "Stop"
$Repo = if ($env:REA_BOOK_REPO) { $env:REA_BOOK_REPO } else { "https://github.com/asimawdah/rea-book.git" }
$Target = if ($InstallDir) { $InstallDir } elseif ($env:REA_BOOK_INSTALL_DIR) { $env:REA_BOOK_INSTALL_DIR } else { Join-Path $env:USERPROFILE ".local\share\rea-book" }

if (Get-Command git -ErrorAction SilentlyContinue) {
    if (Test-Path (Join-Path $Target ".git")) {
        Write-Host "Updating $Target"
        git -C $Target fetch origin $Branch 2>$null
        git -C $Target checkout $Branch 2>$null
        git -C $Target pull --ff-only origin $Branch 2>$null
    } elseif (Test-Path $Target) {
        throw "$Target exists and is not a git repo"
    } else {
        Write-Host "Cloning $Repo -> $Target"
        git clone --depth 1 --branch $Branch $Repo $Target
    }
} else {
    $slug = "asimawdah/rea-book"
    $url = "https://github.com/$slug/archive/refs/heads/$Branch.zip"
    $zip = Join-Path $env:TEMP "rea-book-$Branch.zip"
    Write-Host "Downloading $url"
    Invoke-WebRequest -Uri $url -OutFile $zip -UseBasicParsing
    $extract = Join-Path $env:TEMP "rea-book-extract"
    if (Test-Path $extract) { Remove-Item -Recurse -Force $extract }
    Expand-Archive -Path $zip -DestinationPath $extract
    if (Test-Path $Target) { Remove-Item -Recurse -Force $Target }
    Move-Item (Join-Path $extract "rea-book-$Branch") $Target
}

$install = Join-Path $Target "scripts\install.ps1"
if (-not (Test-Path $install)) { throw "install.ps1 missing in $Target" }

$params = @{}
if ($Dev) { $params.Dev = $true }
if ($BinLink) { $params.BinLink = $true }
if ($Agents) { $params.Agents = $Agents }
if ($Interactive) { $params.Interactive = $true }

& $install @params