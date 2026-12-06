# Installerer helikopter-ntfy som planlagt oppgave på Windows (kjøres som administrator).
# Bruk:  powershell -ExecutionPolicy Bypass -File windows\install.ps1 -Topic <ntfy-emne> [-DryRun]
param(
  [Parameter(Mandatory=$true)][string]$Topic,
  [switch]$DryRun,
  [string]$InstallDir = "C:\ProgramData\helikopter-ntfy"
)
$ErrorActionPreference = "Stop"

# 1. Python (maskinbredt, slik at SYSTEM-kontoen finner den)
$py = Get-Command python -ErrorAction SilentlyContinue
if (-not $py -or $py.Source -like "*WindowsApps*") {
  winget install --id Python.Python.3.12 --scope machine --silent --accept-package-agreements --accept-source-agreements
  $env:Path = [Environment]::GetEnvironmentVariable("Path","Machine")
}
$pyExe = (Get-Command python).Source
Write-Host "Python: $pyExe"

# 2. Kopier koden
$src = Split-Path -Parent $PSScriptRoot
New-Item -ItemType Directory -Force -Path $InstallDir | Out-Null
Copy-Item -Recurse -Force "$src\heli" $InstallDir
$cfg = @{ ntfy_topic = $Topic; dry_run = [bool]$DryRun; log_dir = "$InstallDir\logs"; interval_s = 20; radius_nm = 100 }
$cfg | ConvertTo-Json | Set-Content -Encoding UTF8 "$InstallDir\config.json"

# 3. Planlagt oppgave: start ved oppstart, start på nytt ved feil, ingen tidsgrense
$action  = New-ScheduledTaskAction -Execute $pyExe -Argument "-m heli.poller --config `"$InstallDir\config.json`"" -WorkingDirectory $InstallDir
$trigger = New-ScheduledTaskTrigger -AtStartup
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable `
  -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew
$principal = New-ScheduledTaskPrincipal -UserId "SYSTEM" -LogonType ServiceAccount -RunLevel Highest
Register-ScheduledTask -TaskName "HelikopterNtfy" -Action $action -Trigger $trigger -Settings $settings -Principal $principal -Force | Out-Null
# Vaktbikkje: hvert 5. minutt, starter oppgaven hvis den ikke kjører (IgnoreNew hindrer dobbel kjøring)
$wd = New-ScheduledTaskTrigger -Once -At (Get-Date) -RepetitionInterval (New-TimeSpan -Minutes 5)
Set-ScheduledTask -TaskName "HelikopterNtfy" -Trigger @($trigger, $wd) | Out-Null
Start-ScheduledTask -TaskName "HelikopterNtfy"
Write-Host "Installert. Logger: $InstallDir\logs. Test varsel: python -m heli.poller --config `"$InstallDir\config.json`" --test-ntfy (fra $InstallDir)"
