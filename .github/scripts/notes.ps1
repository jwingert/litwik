# Helpers for the installer workflow: what a step found goes to the job's summary and into annotations, so that it
# can be read without the log. Dot-source it:  . .github/scripts/notes.ps1

function Get-Tail([string]$Text, [int]$Lines) {
  # the last $Lines lines of $Text
  (($Text -split "`r?`n") | Select-Object -Last $Lines) -join "`n"
}

function Send-Summary([string]$Title, [string]$Text) {
  # a heading and the text as a code block, appended to the job's summary
  $fence = '```'
  Add-Content -Path $env:GITHUB_STEP_SUMMARY -Encoding utf8 -Value "### $Title`n`n$fence`n$Text`n$fence`n"
}

function Send-Note([string]$Level, [string]$Title, [string]$Text) {
  # $Text as annotations of $Level (notice, warning or error): at most 8 of 3,500 characters each, the end kept
  if (-not $Text) { $Text = '(no output)' }
  $max = 8 * 3500
  if ($Text.Length -gt $max) { $Text = $Text.Substring($Text.Length - $max) }
  $safe = ($Title -replace '[:,%\r\n]', ' ')
  $n = 0
  for ($i = 0; $i -lt $Text.Length; $i += 3500) {
    $n++
    $part = $Text.Substring($i, [Math]::Min(3500, $Text.Length - $i))
    $part = $part.Replace('%', '%25').Replace("`r", '%0D').Replace("`n", '%0A')
    Write-Host "::$Level title=$safe ($n)::$part"
  }
}
