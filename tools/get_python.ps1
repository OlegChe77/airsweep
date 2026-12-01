# Встроенный (embeddable) Python 3.11.9 для папки программы. Общий код для двух случаев:
#  - build-zip.ps1 собирает им готовую папку python\ для архива (с пакетами: -Packages);
#  - start.ps1 ставит им Python запасным путём, если python\ из архива повреждён или пуст.
# Подключение: . (Join-Path $PSScriptRoot 'tools\get_python.ps1')  → функция Install-EmbeddedPython.
# Запуск напрямую: get_python.ps1 -Target <папка> [-Packages <requirements.txt>]
# Файл должен быть в UTF-8 с BOM, иначе Windows PowerShell 5.1 испортит русский текст.
param([string]$Target, [string]$Packages)

# Хэши сверены с python.org (MD5) и PyPI (SHA-256); у Python — свой SHA-256 (MD5 с python.org совпал).
$PyVersion = '3.11.9'
$PyZipUrl = "https://www.python.org/ftp/python/$PyVersion/python-$PyVersion-embed-amd64.zip"
$PyZipSha256 = '009D6BF7E3B2DDCA3D784FA09F90FE54336D5B60F0E0F305C37F400BF83CFD3B'
$PipWheel = 'pip-26.2.1-py3-none-any.whl'
$PipUrl = "https://files.pythonhosted.org/packages/f3/6e/1736e5b4ae2b778ef2f81c47d797de9f891d4d8acb047a24ca37a60294dd/$PipWheel"
$PipSha256 = '71138ADF1F4CA900CDB7D289C21B7494329F2332B6D85F0E1C42108C0384ED3E'

function Get-Verified($url, $file, $sha256) {
    # Скачанное, у которого не совпал хэш, не используем
    Invoke-WebRequest -UseBasicParsing -Uri $url -OutFile $file
    $hash = (Get-FileHash -Algorithm SHA256 $file).Hash
    if ($hash -ne $sha256) { throw "the file $(Split-Path $file -Leaf) has the wrong hash ($hash) - not using it" }
}

function Install-EmbeddedPython([string]$Dir, [string]$Requirements = '') {
    # Собирает Python в соседней папке и потом переименовывает: недоделанной папки не будет. Возвращает $true/$false.
    Write-Host "Downloading Python $PyVersion from python.org..."
    $temp = Join-Path $env:TEMP ('airsweep-python-' + [guid]::NewGuid())
    $stage = "$Dir.new"
    $ProgressPreference = 'SilentlyContinue'  # без этого Invoke-WebRequest качает в разы медленнее
    try {
        [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
        New-Item -ItemType Directory $temp | Out-Null
        $zip = Join-Path $temp 'python.zip'
        $wheel = Join-Path $temp $PipWheel
        Get-Verified $PyZipUrl $zip $PyZipSha256
        Get-Verified $PipUrl $wheel $PipSha256
        if (Test-Path $stage) { Remove-Item $stage -Recurse -Force }
        Expand-Archive $zip $stage
        # И подпись самого Python: Python Software Foundation
        foreach ($name in 'python.exe', 'python311.dll') {
            $sig = Get-AuthenticodeSignature (Join-Path $stage $name)
            if ($sig.Status -ne 'Valid' -or $sig.SignerCertificate.Subject -notmatch 'O=Python Software Foundation') {
                throw "$name failed the signature check ($($sig.Status))"
            }
        }
        # Пути встроенного Python: стандартная библиотека, Lib\site-packages (через site) и папка программы
        # (иначе не найдётся updater.py). Переменные PYTHON* и пакеты из системы он не видит.
        Set-Content -Encoding ASCII (Join-Path $stage 'python311._pth') @('python311.zip', '.', '..', 'import site')
        # pip: wheel — это zip, распаковываем в site-packages, а потом pip ставит сам себя как положено
        Write-Host 'Installing pip...'
        Add-Type -AssemblyName System.IO.Compression.FileSystem
        [IO.Compression.ZipFile]::ExtractToDirectory($wheel, (Join-Path $stage 'Lib\site-packages'))
        $py = Join-Path $stage 'python.exe'
        & $py -m pip install -q --no-index --force-reinstall --no-warn-script-location --disable-pip-version-check $wheel | Out-Null
        if ($LASTEXITCODE -ne 0) { throw 'pip did not install' }
        if ($Requirements) {
            Write-Host 'Installing packages from requirements.txt...'
            & $py -m pip install -q --no-cache-dir --no-warn-script-location --disable-pip-version-check -r $Requirements | Out-Null
            if ($LASTEXITCODE -ne 0) { throw 'the packages did not install' }
            # По этой копии launch.vbs понимает, что пакеты уже стоят
            Copy-Item $Requirements (Join-Path $stage 'requirements.installed')
        }
        # Лишнее: ярлыки pip с путями этой машины и байт-код (Python сам создаст его при запуске)
        Remove-Item (Join-Path $stage 'Scripts') -Recurse -Force -ErrorAction SilentlyContinue
        Get-ChildItem $stage -Recurse -Directory -Force -Filter '__pycache__' | Remove-Item -Recurse -Force
        if (Test-Path $Dir) { Remove-Item $Dir -Recurse -Force }
        Rename-Item $stage (Split-Path $Dir -Leaf)
        return $true
    } catch {
        Write-Host ('Could not install Python: ' + $_.Exception.Message)
        if (Test-Path $stage) { Remove-Item $stage -Recurse -Force -ErrorAction SilentlyContinue }
        return $false
    } finally {
        Remove-Item $temp -Recurse -Force -ErrorAction SilentlyContinue
    }
}

if ($Target) {  # запуск напрямую, а не подключение через «.»
    if (-not (Install-EmbeddedPython $Target $Packages)) { exit 1 }
}
