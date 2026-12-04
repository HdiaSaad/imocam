# Copies the Dahua NetSDK DLLs imocam needs from the IMOU app install into .\sdk
# (imocam never loads them from the IMOU folder at runtime).
param([string]$Source = "C:\Program Files\Imou_en\bin")
$ErrorActionPreference = "Stop"
$dest = Join-Path $PSScriptRoot "..\sdk"
New-Item -ItemType Directory -Force $dest | Out-Null
# Pruned 2026-12-04: login, query and download work with dhnetsdk.dll alone.
$dlls = @("dhnetsdk.dll")
foreach ($d in $dlls) { Copy-Item (Join-Path $Source $d) $dest -Force }
Write-Host "Copied $($dlls.Count) DLLs to $((Resolve-Path $dest).Path)"
