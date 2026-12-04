# Starts imocam in the background each time you log in to Windows.
$ErrorActionPreference = "Stop"
$repo = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$action = New-ScheduledTaskAction -Execute "$repo\.venv\Scripts\pythonw.exe" `
    -Argument "-m imocam --config `"$repo\config.toml`"" -WorkingDirectory $repo
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$settings = New-ScheduledTaskSettingsSet -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1) `
    -ExecutionTimeLimit ([TimeSpan]::Zero) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
Register-ScheduledTask -TaskName "imocam" -Action $action -Trigger $trigger -Settings $settings `
    -Description "imocam camera viewer and clip sync" -Force | Out-Null
Write-Host "imocam will start at logon. Start it now with: Start-ScheduledTask imocam"
