# "imocam" shortcuts on the desktop and in the Start menu: they open the imocam window
# (or show it if imocam already runs).
$ErrorActionPreference = "Stop"
$repo = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$ico = Join-Path $repo "data\imocam.ico"
if (-not (Test-Path $ico)) {
    & "$repo\.venv\Scripts\python.exe" -c "import sys; from imocam.tray import save_icon; save_icon(sys.argv[1])" $ico
}
$shell = New-Object -ComObject WScript.Shell
$places = @([Environment]::GetFolderPath("Desktop"), (Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs"))
foreach ($dir in $places) {
    $lnk = $shell.CreateShortcut((Join-Path $dir "imocam.lnk"))
    $lnk.TargetPath = "$repo\.venv\Scripts\pythonw.exe"
    $lnk.Arguments = "-m imocam --config `"$repo\config.toml`" --show"
    $lnk.WorkingDirectory = $repo
    $lnk.IconLocation = $ico
    $lnk.Description = "imocam camera viewer"
    $lnk.Save()
}
Write-Host "imocam shortcuts created on the desktop and in the Start menu."
