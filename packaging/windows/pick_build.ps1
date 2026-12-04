# litwik setup for Windows: the PyTorch build for this computer's NVIDIA cards, then each card as "<name> (<cap>)".
#
# Usage:  powershell -NoProfile -ExecutionPolicy Bypass -File pick_build.ps1 [-Smi PATH]
#
# The same rule and output as pick_build in packaging/linux/install.sh (and install.build_for): nvidia-smi is asked for
# name,compute_cap; each line is split at its last comma (the name before it, the capability after it, both trimmed);
# a line without a name or a capability <major>.<minor> is skipped. Cards below capability 5.0 are ignored; none left
# -> cpu; the lowest below 7.5 -> cu126; else cu128. nvidia-smi is the -Smi PATH when given, else the one Get-Command
# finds. The first line is the build, then one line per card. Exit code: 0 always (no nvidia-smi, or one that fails,
# picks cpu). litwik.nsi runs it with nsExec::ExecToStack.
param([string]$Smi = '')

$ErrorActionPreference = 'SilentlyContinue'
$lines = @()
try {
    if (-not $Smi) {
        $command = Get-Command -Name 'nvidia-smi' -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($command) { $Smi = $command.Path }
    }
    if ($Smi) {
        $global:LASTEXITCODE = 0
        $lines = @(& $Smi '--query-gpu=name,compute_cap' '--format=csv,noheader' 2>$null)
        if ($LASTEXITCODE -ne 0) { $lines = @() }  # as in install.sh: a failing nvidia-smi counts as none
    }
} catch {
    $lines = @()
}

$cards = New-Object System.Collections.Generic.List[string]
$lowest = $null
try {
    $text = (@($lines) | ForEach-Object { "$_" }) -join "`n"
    foreach ($line in ($text -split "`r?`n")) {
        $at = $line.LastIndexOf(',')
        if ($at -lt 0) { continue }
        $name = $line.Substring(0, $at).Trim()
        $cap = $line.Substring($at + 1).Trim()
        if (-not $name) { continue }
        if (-not ($cap -match '^([0-9]+)\.([0-9]+)$')) { continue }
        $major = [decimal]$Matches[1]
        $minor = [decimal]$Matches[2]
        $cards.Add("$name ($cap)")
        if ($major -ge 5) {
            if ($null -eq $lowest -or $major -lt $lowest[0] -or ($major -eq $lowest[0] -and $minor -lt $lowest[1])) {
                $lowest = @($major, $minor)
            }
        }
    }
} catch {
    $lowest = $null
    $cards.Clear()
}

if ($null -eq $lowest) {
    Write-Output 'cpu'
} elseif ($lowest[0] -lt 7 -or ($lowest[0] -eq 7 -and $lowest[1] -lt 5)) {
    Write-Output 'cu126'
} else {
    Write-Output 'cu128'
}
foreach ($card in $cards) { Write-Output $card }
exit 0
