# Removes the rule added by allow_lan.ps1 (administrator PowerShell).
Get-NetFirewallRule -DisplayName "imocam (reseau local)" -ErrorAction SilentlyContinue | Remove-NetFirewallRule
Write-Host "imocam is no longer reachable from the local network."
