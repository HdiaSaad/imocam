# Downloads go2rtc (https://github.com/AlexxIT/go2rtc) into .\bin
$ErrorActionPreference = "Stop"
$bin = Join-Path $PSScriptRoot "..\bin"
New-Item -ItemType Directory -Force $bin | Out-Null
$zip = Join-Path $bin "go2rtc_win64.zip"
Invoke-WebRequest "https://github.com/AlexxIT/go2rtc/releases/latest/download/go2rtc_win64.zip" -OutFile $zip
Expand-Archive $zip -DestinationPath $bin -Force
Remove-Item $zip
Move-Item (Join-Path $bin "go2rtc_windows_amd64.exe") (Join-Path $bin "go2rtc.exe") -Force
Write-Host "go2rtc installed in $((Resolve-Path $bin).Path)"
