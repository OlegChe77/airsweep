# Airsweep launcher: checks the bundled Python, puts a shortcut on the desktop and starts the program.
# Called from Airsweep.bat (with a window) and from launch.vbs with --hidden (if python\ is broken).
# Keep this file ASCII only (or UTF-8 with BOM): Windows PowerShell 5.1 misreads anything else.

$AppName = 'Airsweep'
$Host.UI.RawUI.WindowTitle = $AppName
Set-Location $PSScriptRoot
$Hidden = $args -contains '--hidden'

# The program's own Python (embedded 3.11, no packages - the standard library is enough) lives in python\.
# Downloading from python.org (tools\get_python.ps1) is only a fallback if the folder is broken or empty.
. (Join-Path $PSScriptRoot 'tools\get_python.ps1')
$PyDir = Join-Path $PSScriptRoot 'python'
$Python = Join-Path $PyDir 'python.exe'

function Fail($message) {
    if ($Hidden) {
        Add-Type -AssemblyName System.Windows.Forms
        [System.Windows.Forms.MessageBox]::Show($message, $AppName, 'OK', 'Error') | Out-Null
        exit 1
    }
    Write-Host $message -ForegroundColor Red
    Read-Host 'Press Enter to close this window'
    exit 1
}

function Test-Python {
    if (-not (Test-Path $Python)) { return $false }
    try {
        & $Python -c 'import sys, ctypes, ssl; sys.exit(0 if sys.version_info >= (3, 9) else 1)' 2>$null | Out-Null
        return $LASTEXITCODE -eq 0
    } catch { return $false }
}

if (-not (Test-Python)) {
    Write-Host 'The bundled Python is broken or missing, downloading it (internet needed)...'
    if (-not (Install-EmbeddedPython $PyDir) -or -not (Test-Python)) {
        Fail 'Could not install Python. Check your internet connection and start again.'
    }
}

$desktop = [Environment]::GetFolderPath('Desktop')
$link = Join-Path $desktop "$AppName.lnk"
# The first version was called "Proverka Wi-Fi" (in Russian): move its shortcut to the new name instead of leaving two.
$old = Get-ChildItem -Path $desktop -Filter '*.lnk' -ErrorAction SilentlyContinue | Where-Object {
    try { ((New-Object -ComObject WScript.Shell).CreateShortcut($_.FullName)).Arguments -like "*$PSScriptRoot*launch.vbs*" } catch { $false }
}
foreach ($o in $old) { if ($o.FullName -ne $link -and -not (Test-Path $link)) { Rename-Item -LiteralPath $o.FullName -NewName "$AppName.lnk" } }
$needSave = -not (Test-Path $link)
if ($needSave -or $old) {
    try {
        $s = (New-Object -ComObject WScript.Shell).CreateShortcut($link)
        $s.TargetPath = Join-Path $env:WINDIR 'System32\wscript.exe'
        $s.Arguments = '"' + (Join-Path $PSScriptRoot 'launch.vbs') + '"'
        $s.WorkingDirectory = $PSScriptRoot
        $s.IconLocation = (Join-Path $PSScriptRoot 'web\icon.ico') + ',0'
        $s.Description = 'Airsweep: check Wi-Fi, the internet and the home network'
        $s.Save()
        if ($needSave) { Write-Host "A shortcut `"$AppName`" appeared on the desktop." }
    } catch { Write-Host ('Could not create the shortcut: ' + $_.Exception.Message) }
}

Start-Process -FilePath (Join-Path $PyDir 'pythonw.exe') -ArgumentList 'airsweep.py' -WorkingDirectory $PSScriptRoot
if (-not $Hidden) { Write-Host 'Done, the program window is opening.' -ForegroundColor Green; Start-Sleep -Seconds 2 }
