# Opens imocam's port to the home network only (run once, in an administrator PowerShell).
# Only devices on the same local subnet can connect, and they must log in.
param([int]$Port = 8765, [string]$LanIp = "192.168.1.9")
$name = "imocam (reseau local)"
Get-NetFirewallRule -DisplayName $name -ErrorAction SilentlyContinue | Remove-NetFirewallRule
New-NetFirewallRule -DisplayName $name -Direction Inbound -Action Allow -Protocol TCP `
    -LocalPort $Port -LocalAddress $LanIp -RemoteAddress LocalSubnet -Profile Any | Out-Null
Write-Host "Firewall: port $Port open to the local network on $LanIp."
