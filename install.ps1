[CmdletBinding()]
param(
  [string]$WebsiteBaseUrl,
  [switch]$WithTests,
  [switch]$SkipBrowser,
  [string[]]$Targets
)

$ErrorActionPreference = "Stop"
$McpRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$Executable = $null
$CodexConfig = Join-Path $env:USERPROFILE ".codex\config.toml"
$ClaudeConfig = Join-Path $env:APPDATA "Claude\claude_desktop_config.json"
$AntigravityConfig = Join-Path $env:USERPROFILE ".gemini\config\mcp_config.json"

if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
  throw "uv is required. Install it from https://docs.astral.sh/uv/getting-started/installation/ and rerun this script."
}

function Add-CodexRegistration {
  $section = "[mcp_servers.fivehive-mcp]`ncommand = '$Executable'`nargs = []`ncwd = '$McpRoot'`nstartup_timeout_sec = 30.0`ntool_timeout_sec = 600.0`n"
  New-Item -ItemType Directory -Force -Path (Split-Path -Parent $CodexConfig) | Out-Null
  if (-not (Test-Path $CodexConfig)) { New-Item -ItemType File -Force -Path $CodexConfig | Out-Null }
  $existing = Get-Content -LiteralPath $CodexConfig -Raw
  Copy-Item -LiteralPath $CodexConfig -Destination "$CodexConfig.bak" -Force
  if ($existing -match '(?m)^\[mcp_servers\.fivehive-mcp\]') {
    $pattern = '(?ms)^\[mcp_servers\.fivehive-mcp\]\r?\n.*?(?=^\[|\z)'
    $updated = [regex]::Replace($existing, $pattern, [System.Text.RegularExpressions.MatchEvaluator]{ param($match) $section + "`n" })
  } else { $updated = $existing + "`n" + $section }
  Set-Content -LiteralPath $CodexConfig -Value $updated -Encoding UTF8
  Write-Host "Registered FiveHive MCP in Codex: $CodexConfig"
}

function Add-JsonRegistration([string]$Path, [string]$ClientName) {
  $parent = Split-Path -Parent $Path
  New-Item -ItemType Directory -Force -Path $parent | Out-Null
  $root = if (Test-Path $Path) {
    $raw = Get-Content -LiteralPath $Path -Raw
    if ([string]::IsNullOrWhiteSpace($raw)) { [pscustomobject]@{} } else { $raw | ConvertFrom-Json }
  } else { [pscustomobject]@{} }
  if (-not ($root.PSObject.Properties.Name -contains "mcpServers")) { $root | Add-Member -NotePropertyName mcpServers -NotePropertyValue ([pscustomobject]@{}) }
  $server = [pscustomobject]@{ command = $Executable; args = @(); cwd = $McpRoot }
  $existing = $root.mcpServers.PSObject.Properties.Name
  if ($existing -contains "fivehive-mcp") { $root.mcpServers.PSObject.Properties.Remove("fivehive-mcp") }
  $root.mcpServers | Add-Member -NotePropertyName "fivehive-mcp" -NotePropertyValue $server
  if (Test-Path $Path) { Copy-Item -LiteralPath $Path -Destination "$Path.bak" -Force }
  $root | ConvertTo-Json -Depth 20 | Set-Content -LiteralPath $Path -Encoding UTF8
  Write-Host "Registered FiveHive MCP in ${ClientName}: $Path"
}

function Detect-Targets {
  $found = @()
  if ((Test-Path $CodexConfig) -or (Get-Command codex -ErrorAction SilentlyContinue)) { $found += "codex" }
  if ((Test-Path $ClaudeConfig) -or (Get-Command claude -ErrorAction SilentlyContinue)) { $found += "claude" }
  if ((Test-Path $AntigravityConfig) -or (Get-Command antigravity -ErrorAction SilentlyContinue)) { $found += "antigravity" }
  return $found
}

if (-not $Targets -or $Targets.Count -eq 0) {
  $detected = Detect-Targets
  Write-Host "Detected MCP clients: $(if ($detected.Count) { $detected -join ', ' } else { 'none' })"
  Write-Host "Install target options: codex, claude, antigravity, command-only, custom"
  $answer = Read-Host "Install for which target(s)? Enter comma-separated values (default: detected clients, or codex)"
  if ([string]::IsNullOrWhiteSpace($answer)) { $Targets = if ($detected.Count) { $detected } else { @('codex') } }
  else { $Targets = $answer.Split(',') | ForEach-Object { $_.Trim().ToLowerInvariant() } | Where-Object { $_ } }
}

# Validate before installing or touching any client configuration.
foreach ($target in $Targets) {
  if ($target -notin @('codex', 'claude', 'antigravity', 'command-only', 'custom')) { throw "Unknown install target '$target'." }
}
if ($WebsiteBaseUrl) {
  $websiteUri = [uri]$WebsiteBaseUrl
  if (-not $websiteUri.IsAbsoluteUri -or $websiteUri.UserInfo -or $websiteUri.Query -or $websiteUri.Fragment -or $websiteUri.AbsolutePath -ne '/' -or ($websiteUri.Scheme -ne 'https' -and -not ($websiteUri.Scheme -eq 'http' -and $websiteUri.IsLoopback))) { throw 'Use an HTTPS website origin, or HTTP loopback for local development.' }
}

# Check before uv can remove an environment containing a running Windows DLL.
$existingCommand = Join-Path ((uv tool dir --bin).Trim()) 'fivehive-mcp.exe'
$runningMcp = Get-CimInstance Win32_Process | Where-Object {
  $_.Name -eq 'fivehive-mcp.exe' -and $_.ExecutablePath -eq $existingCommand
}
if ($runningMcp) { throw 'FiveHive MCP is running. Disconnect it in your client before updating, then reconnect after installation. No package or client configuration has been changed.' }

$buildDir = Join-Path ([IO.Path]::GetTempPath()) ('fivehive-install-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $buildDir | Out-Null
$constraints = Join-Path $buildDir 'constraints.txt'
$exportArgs = @('export', '--project', $McpRoot, '--frozen', '--no-dev', '--no-emit-project', '--output-file', $constraints)
if ($WithTests) { $exportArgs += @('--extra', 'test') }
& uv @exportArgs | Out-Null
if ($LASTEXITCODE -ne 0) { throw 'The locked dependency export failed.' }
uv build --project $McpRoot --wheel --out-dir $buildDir
if ($LASTEXITCODE -ne 0) { throw 'Building the MCP wheel failed.' }
$wheel = (Get-ChildItem -LiteralPath $buildDir -Filter '*.whl' | Select-Object -First 1).FullName
$installArgs = @('tool', 'install', '--force', '--constraint', $constraints, $wheel)
if ($WithTests) { $installArgs += @('--with', 'pytest', '--with', 'respx') }
& uv @installArgs
if ($LASTEXITCODE -ne 0) { throw 'Installing fivehive-mcp failed.' }
$Executable = Join-Path ((uv tool dir --bin).Trim()) 'fivehive-mcp.exe'
if (-not (Test-Path -LiteralPath $Executable)) { throw 'The installed executable could not be located.' }

$configDir = Join-Path $env:LOCALAPPDATA 'fivehive-mcp'
New-Item -ItemType Directory -Force -Path $configDir | Out-Null
$configPath = Join-Path $configDir 'config.toml'
if (-not (Test-Path -LiteralPath $configPath)) {
  if (-not $WebsiteBaseUrl) { $WebsiteBaseUrl = 'http://localhost:3000' }
  "website_base_url = `"$WebsiteBaseUrl`"`nprofile = `"default`"" | Set-Content -LiteralPath $configPath -Encoding UTF8
} elseif ($WebsiteBaseUrl) {
  $configText = [IO.File]::ReadAllText($configPath)
  # Only update the root setting; retain profile and unrelated settings/tables.
  $firstTable = [regex]::Match($configText, '(?m)^\[')
  $rootEnd = if ($firstTable.Success) { $firstTable.Index } else { $configText.Length }
  $rootText = $configText.Substring(0, $rootEnd)
  $setting = "website_base_url = `"$WebsiteBaseUrl`""
  if ($rootText -match '(?m)^website_base_url\s*=') { $rootText = [regex]::Replace($rootText, '(?m)^website_base_url\s*=.*$', $setting) }
  else { $rootText = $setting + "`n" + $rootText }
  Copy-Item -LiteralPath $configPath -Destination "$configPath.bak" -Force
  [IO.File]::WriteAllText($configPath, $rootText + $configText.Substring($rootEnd))
}
if (-not $SkipBrowser) {
  & $Executable install-browser
  if ($LASTEXITCODE -ne 0) { Write-Warning 'Browser installation failed. Run fivehive-mcp install-browser before rendered verification.' }
}

foreach ($target in $Targets) {
  switch ($target) {
    "codex" { Add-CodexRegistration; & $Executable install-skill }
    "claude" { Add-JsonRegistration -Path $ClaudeConfig -ClientName "Claude Desktop" }
    "antigravity" {
      Add-JsonRegistration -Path $AntigravityConfig -ClientName "Google Antigravity"
      & $Executable install-skill --path (Join-Path $env:USERPROFILE '.gemini\config\skills')
      if ($LASTEXITCODE -ne 0) { throw 'Installing the Antigravity porting skill failed.' }
    }
    "command-only" { Write-Host "Installed the command only; no client config was changed." }
    "custom" {
      $customPath = Read-Host "Enter the JSON config path for the custom MCP client"
      Add-JsonRegistration -Path $customPath -ClientName "custom client"
    }
    default { throw "Unknown install target '$target'. Choose codex, claude, antigravity, command-only, or custom." }
  }
}

Write-Host "Installed fivehive-mcp globally through uv."
Write-Host "Restart or disconnect/reconnect the configured MCP client to load the installed server version."
Write-Host "Config: $configPath"
Write-Host "Run: fivehive-mcp"
Write-Host "Source setup for Codex: run /plugins, search for Google Drive, install it, and connect the Google account when prompted. Use the connector's streamed DOCX fetch and pass its file reference to start_port; ordinary exports are limited to 10 MB."
Write-Host "The old JSON-editing tools are hidden; set FIVEHIVE_MCP_LEGACY_TOOLS=1 in the MCP client environment only if you need them."
Write-Host 'Run fivehive-mcp doctor to check website compatibility, connection state and Chromium.'
Write-Host 'After reconnecting, call doctor in the client and compare portingCheckerVersion and portingChecks with a fresh terminal doctor result. A terminal check alone does not verify the connected process.'
Write-Host 'Workflow: inspect the complete converter draft, check locally, fix confirmed findings, then finish directly (it includes local checks). Read cached source.txt instead of fetching Drive paragraphs. Use line edits or native patches for long math. Wide source-table layout notes are disclosed without another stage; real render/image/content errors still require correction.'
Write-Host 'Use appliedSettings for prior user decisions and sourceImageFiles to inspect originals directly. Preserve composite choice figures without cropping. Local reports include complete editable fields; draft reads return up to 500 lines. Scoped preview inspection supplies its own authenticated screenshot.'
Remove-Item -LiteralPath $constraints, $wheel -Force
$buildIgnore = Join-Path $buildDir '.gitignore'
if (Test-Path -LiteralPath $buildIgnore) { Remove-Item -LiteralPath $buildIgnore -Force }
[IO.Directory]::Delete($buildDir)
