# ============================================================
#  Burnout Native Universal Compiler — Windows Installer
#
#  Installs the 100% standalone `burnout.exe` (Cryo + Pyro VM,
#  ZERO Python/Go/Node required for Cryo) + stdlib `lib/*.cryo`,
#  configures universal language support, records the user's
#  explicit opt-in signature for auto-update, and supports a
#  project-local `-Portable` mode that never touches PATH.
#
#  Examples:
#    .\install.ps1
#    .\install.ps1 -Langs "cryo,go,node,python,rust" -AutoUpdate
#    .\install.ps1 -Portable -InstallDir ".\burnout-portable" -NoAutoUpdate
# ============================================================
param(
    [string]$InstallDir = "",
    [switch]$Portable,
    [string]$Langs = "",
    [switch]$AutoUpdate,
    [switch]$NoAutoUpdate,
    [switch]$NoPath,
    [string]$SourceExe = "",
    [string]$LibDir = "",
    [string]$UpdateUrl = "https://api.github.com/repos/Victor-477/Burnout/releases/latest",
    [switch]$NonInteractive
)

$ErrorActionPreference = "Stop"

Write-Host ""
Write-Host "  Burnout v1.2.0 — 100% Native Standalone Universal Compiler Installer" -ForegroundColor Cyan
Write-Host "  Architecture: Self-hosted Cryo + Pyro VM (zero external runtime for Cryo)" -ForegroundColor DarkGray
Write-Host ""

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$RepoRoot = Split-Path -Parent (Split-Path -Parent $ScriptDir)

# 1. Interactive prompts when flags were omitted
if (-not $NonInteractive) {
    if (-not $Portable -and $InstallDir -eq "") {
        $modeAns = Read-Host "Modo de instalacao: [1] Global no computador (padrao) ou [2] Portable dentro do projeto?"
        if ($modeAns -eq "2") { $Portable = $true }
    }
    if ($Langs -eq "") {
        Write-Host "Linguagens disponiveis alem do Cryo: go, node, python, c, cpp, rust, csharp, typescript, java, zig"
        $lAns = Read-Host "Linguagens extras para ativar (separadas por virgula, ou Enter para todas)"
        if ([string]::IsNullOrWhiteSpace($lAns)) {
            $Langs = "cryo,go,node,python,c,cpp,rust,csharp,typescript,java,zig"
        } else {
            $Langs = "cryo,$lAns"
        }
    }
    if (-not $AutoUpdate -and -not $NoAutoUpdate) {
        $auAns = Read-Host "Deseja assinar e ativar o auto-update automatico quando houver internet? [s/N]"
        if ($auAns -match "^[sSyY]") { $AutoUpdate = $true } else { $NoAutoUpdate = $true }
    }
}

if ($Langs -eq "") {
    $Langs = "cryo,go,node,python,c,cpp,rust,csharp,typescript,java,zig"
}

if ($InstallDir -eq "") {
    if ($Portable) {
        $InstallDir = Join-Path (Get-Location).Path "burnout-portable"
    } else {
        $InstallDir = Join-Path $env:LOCALAPPDATA "Burnout"
    }
}

# 2. Locate native burnout.exe binary
if ($SourceExe -eq "") {
    $candidates = @(
        (Join-Path $RepoRoot "build\burnout.exe"),
        (Join-Path $RepoRoot "build\cryoc_native.exe"),
        (Join-Path $ScriptDir "burnout.exe")
    )
    foreach ($c in $candidates) {
        if (Test-Path $c) { $SourceExe = $c; break }
    }
}
if ($SourceExe -eq "" -or -not (Test-Path $SourceExe)) {
    throw "[burnout installer] Native binary 'burnout.exe' not found. Build it first with: python Burnout/cryoc.py build-self --verify"
}

if ($LibDir -eq "") {
    $candLib = Join-Path $RepoRoot "Cryo\lib"
    if (Test-Path $candLib) { $LibDir = $candLib }
}

# 3. Create target directories and copy standalone executable + stdlib
New-Item -ItemType Directory -Force -Path $InstallDir | Out-Null
$DstLib = Join-Path $InstallDir "lib"
New-Item -ItemType Directory -Force -Path $DstLib | Out-Null

$DstExe = Join-Path $InstallDir "burnout.exe"
Copy-Item -Path $SourceExe -Destination $DstExe -Force

if ($LibDir -ne "" -and (Test-Path $LibDir)) {
    Get-ChildItem -Path $LibDir -Filter "*.cryo" | ForEach-Object {
        Copy-Item -Path $_.FullName -Destination (Join-Path $DstLib $_.Name) -Force
    }
}

# 4. Write burnout.json with user's language choices & explicit auto-update signature
$langList = @("cryo")
foreach ($item in ($Langs -split ",")) {
    $clean = $item.Trim().ToLowerInvariant()
    if ($clean -ne "" -and ($langList -notcontains $clean)) {
        $langList += $clean
    }
}

$auEnabled = [bool]($AutoUpdate -and -not $NoAutoUpdate)
$signedBy = ""
$signedAt = ""
if ($auEnabled) {
    $signedBy = if ($env:USERNAME) { $env:USERNAME } else { "user" }
    $signedAt = (Get-Date).ToUniversalTime().ToString("yyyy-MM-ddTHH:mm:ssZ")
}

$cfgObj = [ordered]@{
    version              = "1.2.0"
    mode                 = $(if ($Portable) { "portable" } else { "installed" })
    portable             = [bool]$Portable
    auto_update          = $auEnabled
    auto_update_signed_by = $signedBy
    auto_update_signed_at = $signedAt
    update_url           = $UpdateUrl
    languages            = $langList
}
$cfgJson = $cfgObj | ConvertTo-Json -Depth 4
[System.IO.File]::WriteAllText((Join-Path $InstallDir "burnout.json"), $cfgJson, (New-Object System.Text.UTF8Encoding($false)))

# 5. Optionally update user PATH (never in Portable mode)
if (-not $Portable -and -not $NoPath) {
    $userPath = [Environment]::GetEnvironmentVariable("Path", "User")
    if (-not $userPath) { $userPath = "" }
    $parts = $userPath -split ";" | Where-Object { $_ -ne "" }
    if ($parts -notcontains $InstallDir) {
        $newPath = ($parts + $InstallDir) -join ";"
        [Environment]::SetEnvironmentVariable("Path", $newPath, "User")
        Write-Host "[burnout installer] Added $InstallDir to user PATH (open a new terminal to use 'burnout')." -ForegroundColor Green
    }
}

$szKB = [math]::Round((Get-Item $DstExe).Length / 1024, 1)
Write-Host ""
Write-Host "[burnout installer] Installed successfully!" -ForegroundColor Green
Write-Host "  Mode        : $(if ($Portable) { 'PORTABLE (project-local)' } else { 'INSTALLED' })"
Write-Host "  Binary      : $DstExe ($szKB KB)"
Write-Host "  Languages   : $($langList -join ', ')"
Write-Host "  Auto-Update : $(if ($auEnabled) { "SIGNED & ENABLED by $signedBy at $signedAt" } else { 'DISABLED (opt-in via: burnout config auto-update on)' })"
Write-Host ""

# 6. Verify installation using the native binary itself
& $DstExe version
