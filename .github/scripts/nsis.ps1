# Puts makensis (NSIS 3) on PATH for this step and the later ones; installs NSIS with Chocolatey where the runner
# image has none. Prints the version.
$ErrorActionPreference = 'Continue'
$dir = "${env:ProgramFiles(x86)}\NSIS"
if (-not (Get-Command makensis -ErrorAction SilentlyContinue)) {
  if (-not (Test-Path "$dir\makensis.exe")) {
    choco install nsis -y --no-progress | Out-Host
  }
  if (-not (Test-Path "$dir\makensis.exe")) {
    Write-Host "::error title=NSIS::no makensis.exe in $dir after choco install nsis"
    exit 1
  }
  Add-Content -Path $env:GITHUB_PATH -Value $dir
  $env:Path += ";$dir"
}
Write-Host "makensis: $((Get-Command makensis).Source)"
makensis /VERSION
Write-Host ''
exit 0
