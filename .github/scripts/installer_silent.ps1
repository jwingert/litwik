# Runs litwik's Windows setup.exe without its pages, on a runner, and checks what it leaves behind:
#   a folder with other files in it is refused (exit 2, nothing written)
#   a silent install into an empty folder (/S /BUILD=cpu /NOMODELS /MODELS= /D=), and a second setup.exe while it runs
#   litwik doctor from the installed program
#   an upgrade: setup.exe /S /NOMODELS with no folders named goes where the earlier install is
#   the release workflow's checks: doctor --json, test_pick_build.py with the installed Python, and an install cut
#   off part way (Lib deleted, done=0) that the next setup.exe installs again
#   the uninstaller: the program folder goes, the models folder and .litwik stay
#   the same install, doctor and uninstall with a space and an accented letter in both folders
# Usage:  installer_silent.ps1 -Setup <path to litwik-<version>-windows-x86_64-setup.exe>
# Every check is a line "ok" or "FAIL"; the lines go to the job's summary and into annotations. Exit code 1 when a
# check failed. It installs for the runner's user and removes it again; it is not for a machine someone works on.
param([Parameter(Mandatory)][string]$Setup)

$ErrorActionPreference = 'Continue'
. "$PSScriptRoot/notes.ps1"

$lines = [System.Collections.Generic.List[string]]::new()
$script:failed = 0
function Check([bool]$Ok, [string]$Message) {
  if (-not $Ok) { $script:failed++ }
  $line = ($Ok ? 'ok    ' : 'FAIL  ') + $Message
  $lines.Add($line); Write-Host $line
}
function Info([string]$Message) { $line = '      ' + $Message; $lines.Add($line); Write-Host $line }
function Start-Setup([string]$Exe, [string[]]$Arguments) {
  # /D= goes last and takes no quotes, so the folders here have no spaces in them
  $p = Start-Process -FilePath $Exe -ArgumentList $Arguments -PassThru
  $null = $p.Handle  # without it a finished process has no ExitCode
  $p
}
function Wait-Setup($Process, [int]$Seconds) {
  # the exit code, or -999 when it was still running after $Seconds (it is stopped then)
  if (-not $Process.WaitForExit($Seconds * 1000)) { try { $Process.Kill() } catch {}; return -999 }
  $Process.ExitCode
}
function Read-SetupFile([string]$Folder) {
  # the file's lines joined with " | ", and $script:setupEncoding: the installer writes UTF-16LE (FileWriteUTF16LE)
  $file = Join-Path $Folder 'litwik-setup.txt'
  if (-not (Test-Path $file)) { $script:setupEncoding = 'no file'; return '(no litwik-setup.txt)' }
  $bytes = [IO.File]::ReadAllBytes($file)
  if ($bytes.Length -ge 2 -and $bytes[0] -eq 0xFF -and $bytes[1] -eq 0xFE) {
    $script:setupEncoding = 'UTF-16LE with a byte-order mark'
    $text = [Text.Encoding]::Unicode.GetString($bytes, 2, $bytes.Length - 2)
  } elseif ($bytes -contains 0) {
    $script:setupEncoding = 'UTF-16LE without a byte-order mark'
    $text = [Text.Encoding]::Unicode.GetString($bytes)
  } else {
    $script:setupEncoding = 'UTF-8 or ASCII'
    $text = [Text.Encoding]::UTF8.GetString($bytes)
  }
  (($text -split "`r?`n") | Where-Object { $_ -ne '' }) -join ' | '
}
function Get-Value([string]$Joined, [string]$Key) {
  foreach ($part in ($Joined -split ' \| ')) { if ($part.StartsWith("$Key=")) { return $part.Substring($Key.Length + 1) } }
  $null
}

$root = Join-Path $env:RUNNER_TEMP 'litwik-installer-test'
if (Test-Path $root) { Remove-Item $root -Recurse -Force }
New-Item -ItemType Directory $root | Out-Null
$program = "$root\program"; $models = "$root\models"; $other = "$root\other"; $third = "$root\program3"
$key = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\litwik'
$menu = Join-Path $env:APPDATA 'Microsoft\Windows\Start Menu\Programs\litwik.lnk'
$dot = Join-Path $env:USERPROFILE '.litwik'
Info "setup: $(Split-Path $Setup -Leaf), $('{0:N0}' -f (Get-Item $Setup).Length) bytes; test folders under $root"
$smi = Get-Command nvidia-smi -ErrorAction SilentlyContinue
Info "nvidia-smi on this runner: $($smi ? $smi.Source : 'none')"

# --- a folder with other files in it
New-Item -ItemType Directory $other | Out-Null
Set-Content "$other\notes.txt" 'not litwik'
$code = Wait-Setup (Start-Setup $Setup @('/S', '/BUILD=cpu', '/NOMODELS', "/MODELS=$models", "/D=$other")) 300
Check ($code -eq 2) "a folder with other files in it: exit 2 (got $code)"
$holds = (Get-ChildItem $other -Force | ForEach-Object Name) -join ', '
Check ($holds -eq 'notes.txt') "nothing was written into it (it holds: $holds)"
Check (-not (Test-Path $key)) 'no uninstall entry after the refused run'
Info "after the refused run: models folder there: $(Test-Path $models); .litwik there: $(Test-Path $dot)"

# --- a bad /BUILD=
$code = Wait-Setup (Start-Setup $Setup @('/S', '/BUILD=cu999', '/NOMODELS', "/D=$third")) 300
Check ($code -eq 2) "/BUILD=cu999: exit 2 (got $code)"
Check (-not (Test-Path $third)) 'the run with a bad /BUILD= wrote nothing'

# --- a silent install, and a second setup.exe while it runs
$started = Get-Date
$first = Start-Setup $Setup @('/S', '/BUILD=cpu', '/NOMODELS', "/MODELS=$models", "/D=$program")
Start-Sleep -Seconds 8
$running = -not $first.HasExited
$code = Wait-Setup (Start-Setup $Setup @('/S', '/BUILD=cpu', '/NOMODELS', "/D=$third")) 300
if ($running -and -not $first.HasExited) {
  Check ($code -eq 2) "a second setup.exe while one runs: exit 2 (got $code)"
  Check (-not (Test-Path $third)) 'the second setup.exe wrote nothing'
} else {
  Check $false "the first setup.exe had ended before the second could be tried (running at 8 s: $running; the second's exit: $code)"
}
$code = Wait-Setup $first 3000
$took = [int]((Get-Date) - $started).TotalSeconds
Check ($code -eq 0) "setup.exe /S /BUILD=cpu /NOMODELS /MODELS= /D=: exit 0 (got $code, after $took s)"
$setupTxt = Read-SetupFile $program
Info "litwik-setup.txt ($script:setupEncoding): $setupTxt"
Check ((Get-Value $setupTxt 'build') -eq 'cpu') 'litwik-setup.txt: build=cpu'
Check ((Get-Value $setupTxt 'done') -eq '1') 'litwik-setup.txt: done=1'
Check ([bool](Get-Value $setupTxt 'version')) "litwik-setup.txt: version= is set ($(Get-Value $setupTxt 'version'))"
Check ((Get-Value $setupTxt 'models') -eq $models) "litwik-setup.txt: models= is the folder given ($(Get-Value $setupTxt 'models'))"
foreach ($name in 'litwik.exe', 'uninstall.exe', 'python') { Check (Test-Path "$program\$name") "$name is in the program folder" }
Info "the program folder holds: $((Get-ChildItem $program -Force -ErrorAction SilentlyContinue | ForEach-Object Name) -join ', ')"
Check (Test-Path $menu) 'the Start menu entry litwik.lnk is there'
$entry = Get-ItemProperty $key -ErrorAction SilentlyContinue
Check ($entry.InstallLocation -eq $program) "the uninstall entry names the program folder ($($entry.InstallLocation))"
Info "uninstall entry: DisplayName=$($entry.DisplayName) DisplayVersion=$($entry.DisplayVersion) UninstallString=$($entry.UninstallString)"
$python = [Environment]::GetEnvironmentVariable('PYAPP_INSTALL_DIR_LITWIK', 'User')
Check ($python -eq "$program\python") "PYAPP_INSTALL_DIR_LITWIK is set for the user ($python)"
Info "after the install: models folder there: $(Test-Path $models); .litwik there: $(Test-Path $dot)"
if (Test-Path $dot) { Info ".litwik holds: $((Get-ChildItem $dot -Force | ForEach-Object Name) -join ', ')" }

# --- litwik doctor, as a new terminal would run it (the user's variable in the environment)
if (Test-Path "$program\litwik.exe") {
  $env:PYAPP_INSTALL_DIR_LITWIK = $python
  cmd /c "`"$program\litwik.exe`" doctor > `"$root\doctor.log`" 2>&1"
  $code = $LASTEXITCODE
  Check ($code -eq 0) "litwik doctor from the installed program: exit 0 (got $code)"
  foreach ($l in (Get-Content "$root\doctor.log" -ErrorAction SilentlyContinue | Select-Object -Last 25)) { Info "doctor: $l" }
}

# --- an upgrade: no folders named
$started = Get-Date
$code = Wait-Setup (Start-Setup $Setup @('/S', '/NOMODELS')) 3000
$took = [int]((Get-Date) - $started).TotalSeconds
Check ($code -eq 0) "setup.exe /S /NOMODELS again, no folders named: exit 0 (got $code, after $took s)"
$again = Read-SetupFile $program
Info "litwik-setup.txt after it: $again"
Check ((Get-Value $again 'models') -eq $models) 'the upgrade kept the earlier models folder'
Check ((Get-Value $again 'done') -eq '1') 'the upgrade ends with done=1'
Info "the build the installer picked for this runner (no /BUILD=): $(Get-Value $again 'build')"
Check ((Get-ItemProperty $key -ErrorAction SilentlyContinue).InstallLocation -eq $program) 'the upgrade went into the earlier program folder'
$default = Join-Path $env:LOCALAPPDATA 'Programs\litwik'
Check (-not (Test-Path $default)) "nothing was installed in the default folder $default"

# --- the Windows checks of the release workflow (ci.yml, installer-check), which itself runs only on a tag v* or by
# hand: the same statements, so that a mistake in them shows here first
if (Test-Path "$program\litwik.exe") {
  $env:PYAPP_INSTALL_DIR_LITWIK = "$program\python"
  & "$program\litwik.exe" doctor --json > "$root\doctor.json"
  $code = $LASTEXITCODE
  Check ($code -eq 0) "litwik doctor --json: exit 0 (got $code)"
  $installed = $null
  try { $installed = (Get-Content "$root\doctor.json" -Raw | ConvertFrom-Json).python } catch { Info "doctor.json does not parse: $_" }
  Check ([bool]$installed) "doctor.json names the installed Python ($installed)"
  if ($installed) {
    Push-Location (Resolve-Path "$PSScriptRoot\..\..")
    cmd /c "`"$installed`" tests\test_pick_build.py > `"$root\pick.log`" 2>&1"
    $code = $LASTEXITCODE
    Pop-Location
    Check ($code -eq 0) "tests\test_pick_build.py with the installed Python: exit 0 (got $code)"
    foreach ($l in (Get-Content "$root\pick.log" -ErrorAction SilentlyContinue | Where-Object { $_ -match 'FAIL|checks passed|Error|Traceback' } | Select-Object -Last 6)) { Info "test_pick_build: $l" }
  }

  # a Python cut off part way: Lib deleted and done=0, then setup.exe again
  $marker = "$program\litwik-setup.txt"
  $utf16 = [System.Text.UnicodeEncoding]::new($false, $false)
  $before = [System.IO.File]::ReadAllText($marker, $utf16)
  Check ($before -match '(?m)^done=1\r?$') 'litwik-setup.txt reads done=1 before the cut'
  $libs = @(Get-ChildItem "$program\python" -Directory -Recurse -Depth 2 | Where-Object Name -eq 'Lib')
  Check ($libs.Count -gt 0) "the installed Python has a Lib folder ($(($libs | ForEach-Object FullName) -join ', '))"
  $libs | ForEach-Object { if (Test-Path $_.FullName) { Remove-Item $_.FullName -Recurse -Force } }
  $left = @($libs | Where-Object { Test-Path $_.FullName })
  Check ($left.Count -eq 0) "Lib is deleted ($($left.Count) left)"
  [System.IO.File]::WriteAllText($marker, ($before -replace '(?m)^done=[^\r\n]*', 'done=0'), $utf16)
  Check ([System.IO.File]::ReadAllText($marker, $utf16) -match '(?m)^done=0\r?$') 'done=0 is written'
  $started = Get-Date
  $code = Wait-Setup (Start-Setup $Setup @('/S', '/BUILD=cpu', '/NOMODELS', "/D=$program")) 3000
  $took = [int]((Get-Date) - $started).TotalSeconds
  Check ($code -eq 0) "setup.exe /S /BUILD=cpu /NOMODELS /D= over the cut-off install: exit 0 (got $code, after $took s)"
  $after = Read-SetupFile $program
  Info "litwik-setup.txt after it: $after"
  Check ((Get-Value $after 'done') -eq '1') 'it ends with done=1'
  Check ((Get-Value $after 'models') -eq $models) 'it kept the models folder'
  $back = @($libs | Where-Object { Test-Path $_.FullName })
  Check ($back.Count -eq $libs.Count) "Lib is there again ($($back.Count) of $($libs.Count))"
  cmd /c "`"$program\litwik.exe`" doctor > `"$root\doctor3.log`" 2>&1"
  $code = $LASTEXITCODE
  Check ($code -eq 0) "litwik doctor after it: exit 0 (got $code)"
  foreach ($l in (Get-Content "$root\doctor3.log" -ErrorAction SilentlyContinue | Where-Object { $_ -match 'Python:|PyTorch:|A small wiki|All that litwik|Traceback|Error' } | Select-Object -First 8)) { Info "doctor: $l" }
}

# --- the uninstaller
$hadModels = Test-Path $models; $hadDot = Test-Path $dot
if (Test-Path "$program\uninstall.exe") {
  $code = Wait-Setup (Start-Setup "$program\uninstall.exe" @('/S')) 600
  # an NSIS uninstaller copies itself to a temp folder and returns at once: wait for the folder to go
  $gone = $false
  foreach ($i in 1..90) { if (-not (Test-Path $program)) { $gone = $true; break }; Start-Sleep -Seconds 2 }
  Check $gone "uninstall.exe /S removed the program folder (first exit code $code)"
  if (-not $gone) { Info "it still holds: $((Get-ChildItem $program -Force | ForEach-Object Name) -join ', ')" }
  Check (-not (Test-Path $key)) 'the uninstall entry is gone'
  Check (-not (Test-Path $menu)) 'the Start menu entry is gone'
  Check ((Test-Path $models) -eq $hadModels) "the models folder is as before the uninstall (there: $(Test-Path $models))"
  Check ((Test-Path $dot) -eq $hadDot) ".litwik is as before the uninstall (there: $(Test-Path $dot))"
  Info "PYAPP_INSTALL_DIR_LITWIK for the user after the uninstall: '$([Environment]::GetEnvironmentVariable('PYAPP_INSTALL_DIR_LITWIK', 'User'))'"
} else {
  Check $false 'no uninstall.exe to run'
}

# --- folders with a space and a letter outside ASCII in them
$e = [char]0xE9  # e with an acute accent, written by its number so that this file stays ASCII
$program2 = "$root\litwik test $e\p"; $models2 = "$root\models $e"
# one string: /MODELS= takes its value in quotes; /D= goes last, takes none, and runs to the end of the line
$code = Wait-Setup (Start-Setup $Setup "/S /BUILD=cpu /NOMODELS /MODELS=`"$models2`" /D=$program2") 3000
Check ($code -eq 0) "folders with a space and an accented letter, /S /BUILD=cpu /NOMODELS: exit 0 (got $code)"
$setupTxt = Read-SetupFile $program2
Info "litwik-setup.txt there ($script:setupEncoding): $setupTxt"
Check ((Get-Value $setupTxt 'models') -ceq $models2) "its models= reads back exactly ($(Get-Value $setupTxt 'models'))"
Check ((Get-Value $setupTxt 'done') -eq '1') 'its done=1'
Check ((Get-ItemProperty $key -ErrorAction SilentlyContinue).InstallLocation -ceq $program2) 'the uninstall entry names that program folder'
$python = [Environment]::GetEnvironmentVariable('PYAPP_INSTALL_DIR_LITWIK', 'User')
Check ($python -ceq "$program2\python") "PYAPP_INSTALL_DIR_LITWIK names its python folder ($python)"
Check (Test-Path -LiteralPath $models2) 'the models folder with the accented letter was made'
if (Test-Path -LiteralPath "$program2\litwik.exe") {
  $env:PYAPP_INSTALL_DIR_LITWIK = $python
  $d = Start-Process -FilePath "$program2\litwik.exe" -ArgumentList 'doctor' -PassThru -NoNewWindow `
    -RedirectStandardOutput "$root\doctor2.log" -RedirectStandardError "$root\doctor2.err"
  $null = $d.Handle
  $code = Wait-Setup $d 1800
  Check ($code -eq 0) "litwik doctor from that folder: exit 0 (got $code)"
  foreach ($l in (Get-Content "$root\doctor2.log" -ErrorAction SilentlyContinue | Where-Object { $_ -match 'Python:|Settings folder|All that litwik|not ' } | Select-Object -First 8)) { Info "doctor: $l" }
  foreach ($l in (Get-Content "$root\doctor2.err" -ErrorAction SilentlyContinue | Select-Object -Last 8)) { Info "doctor, stderr: $l" }
} else {
  Check $false 'no litwik.exe in that folder'
}
if (Test-Path -LiteralPath "$program2\uninstall.exe") {
  $code = Wait-Setup (Start-Setup "$program2\uninstall.exe" @('/S')) 600
  $gone = $false
  foreach ($i in 1..90) { if (-not (Test-Path -LiteralPath $program2)) { $gone = $true; break }; Start-Sleep -Seconds 2 }
  Check $gone "uninstall.exe /S removed that program folder (first exit code $code)"
  if (-not $gone) { Info "it still holds: $((Get-ChildItem -LiteralPath $program2 -Force | ForEach-Object Name) -join ', ')" }
  Check (-not (Test-Path $key)) 'its uninstall entry is gone'
  Check (Test-Path -LiteralPath $models2) 'its models folder stays'
  Info "the folder above it (litwik test $e) is still there: $(Test-Path -LiteralPath (Split-Path $program2 -Parent))"
} else {
  Check $false 'no uninstall.exe in that folder'
}

$text = $lines -join "`n"
Send-Summary "setup.exe run silently: $script:failed checks failed" $text
Send-Note ($script:failed ? 'error' : 'notice') "silent checks, $script:failed failed" $text
exit ($script:failed ? 1 : 0)
