# Builds the two release archives into dist\ (both contain one folder, Airsweep\):
#   airsweep.zip         - full, with the bundled Python 3.11 (python\): nothing is downloaded on the first start;
#   airsweep-update.zip  - the same without python\ (~0.5 MB): this is what the self-update downloads (name = ASSET in updater.py).
# Personal data (data\, cache\), development notes, design\ and docs\ and git files are not included.
# Run: powershell -NoProfile -ExecutionPolicy RemoteSigned -File tools\build_zip.ps1
# Keep this file ASCII only: Windows PowerShell 5.1 misreads anything else.

$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.IO.Compression, System.IO.Compression.FileSystem

$Name = 'Airsweep'
$Root = Split-Path $PSScriptRoot -Parent
$Out = Join-Path $Root 'dist\airsweep.zip'
$OutUpdate = Join-Path $Root 'dist\airsweep-update.zip'

# Names in the program folder root that we do not take
$Skip = @('data', 'cache', 'python', 'dist', 'docs', 'design')

$files = Get-ChildItem $Root -Force | Where-Object { $Skip -notcontains $_.Name -and $_.Name -notlike '.*' -and -not ($_.Name -like '*.md' -and $_.Name -notlike 'README*') } |
    ForEach-Object { if ($_.PSIsContainer) { Get-ChildItem $_.FullName -Recurse -File -Force } else { $_ } } |
    Where-Object { $_.FullName -notmatch '\\__pycache__\\' -and $_.Extension -ne '.pyc' -and $_.Name -notlike '*.upd' }

foreach ($need in 'airsweep.py', 'updater.py', 'VERSION', 'start.ps1', 'launch.vbs', 'Airsweep.bat', 'web\index.html', 'lang\ru.json', 'tools\get_python.ps1') {
    if (-not (Test-Path (Join-Path $Root $need))) { throw "Missing file: $need" }
}
$PyDir = Join-Path $Root 'python'
if (-not (Test-Path (Join-Path $PyDir 'pythonw.exe'))) { throw 'python\ is missing: run tools\get_python.ps1 first' }
$pyFiles = Get-ChildItem $PyDir -Recurse -File -Force | Where-Object { $_.FullName -notmatch '\\__pycache__\\' -and $_.Extension -ne '.pyc' }

# Write the entries ourselves with "/": Compress-Archive in PowerShell 5.1 writes "\", and other programs read that as part of the name.
function New-Zip($path, $entries) {
    New-Item -ItemType Directory -Force (Split-Path $path) | Out-Null
    if (Test-Path $path) { Remove-Item $path }
    $zip = [System.IO.Compression.ZipFile]::Open($path, 'Create')
    try {
        foreach ($e in $entries) {
            [System.IO.Compression.ZipFileExtensions]::CreateEntryFromFile($zip, $e.Path, $e.Entry, 'Optimal') | Out-Null
        }
    } finally { $zip.Dispose() }
}

$appEntries = foreach ($f in $files) {
    $rel = $f.FullName.Substring($Root.Length + 1) -replace '\\', '/'
    [pscustomobject]@{ Path = $f.FullName; Entry = "$Name/$rel" }
}
$pyEntries = foreach ($f in $pyFiles) {
    [pscustomobject]@{ Path = $f.FullName; Entry = "$Name/python/" + ($f.FullName.Substring($PyDir.Length + 1) -replace '\\', '/') }
}

New-Zip $OutUpdate $appEntries
New-Zip $Out (@($appEntries) + @($pyEntries))

foreach ($z in $Out, $OutUpdate) {
    $size = (Get-Item $z).Length
    Write-Host ("Done: $z ({0:N1} MB)" -f ($size / 1MB)) -ForegroundColor Green
    Write-Host ('SHA-256: ' + (Get-FileHash -Algorithm SHA256 $z).Hash.ToLower())
}
Write-Host "Program files: $(@($appEntries).Count), python files: $(@($pyEntries).Count)"
