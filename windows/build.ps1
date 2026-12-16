# Builds the Windows release of Orb: PyInstaller -> portable ZIP + Setup.exe
# Run: powershell -ExecutionPolicy Bypass -File windows\build.ps1
# Output: build\release
$ErrorActionPreference = 'Stop'
$win = Split-Path -Parent $MyInvocation.MyCommand.Path
$root = Split-Path -Parent $win
$py = Join-Path $root 'pc\.venv\Scripts\python.exe'
$version = (Select-String -Path (Join-Path $root 'pc\orb.py') -Pattern '^VERSION = "(.+)"').Matches[0].Groups[1].Value
$build = Join-Path $root 'build'
$dist = Join-Path $build 'dist\Orb'
$rel = Join-Path $build 'release'
$adbSrc = if ($env:ORB_PLATFORM_TOOLS) { $env:ORB_PLATFORM_TOOLS } else { Join-Path $env:USERPROFILE 'Android\platform-tools' }
$drvSrc = Join-Path $env:USERPROFILE 'Android\usb_driver'
$iscc = @("$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe", "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe") | Where-Object { Test-Path $_ } | Select-Object -First 1

function Run($exe) {
    & $exe @args
    if ($LASTEXITCODE -ne 0) { throw "failed: $exe $args" }
}

Write-Host "== Orb $version"
foreach ($p in "$build\dist", "$build\work", $rel) { if (Test-Path $p) { Remove-Item -Recurse -Force $p } }
New-Item -ItemType Directory -Force $rel | Out-Null

# 1) Icon
Run $py (Join-Path $win 'make_icon.py') (Join-Path $win 'orb.ico')

# 2) PyInstaller (folder mode starts faster than one-file)
Run $py -m PyInstaller --noconfirm --clean --windowed --name Orb `
    --icon (Join-Path $win 'orb.ico') `
    --add-data "$(Join-Path $win 'orb.ico');." `
    --exclude-module tkinter --exclude-module PySide6.QtWebEngineCore --exclude-module PySide6.QtQml `
    --exclude-module PySide6.QtQuick --exclude-module PySide6.Qt3DCore --exclude-module PySide6.QtMultimedia `
    --exclude-module PySide6.QtPdf --exclude-module PySide6.QtCharts --exclude-module PySide6.QtDataVisualization `
    --distpath "$build\dist" --workpath "$build\work" --specpath $build `
    (Join-Path $root 'pc\orb.py')

# 3) Extra files: adb, phone app, USB driver, readme
New-Item -ItemType Directory -Force "$dist\adb" | Out-Null
foreach ($f in 'adb.exe', 'AdbWinApi.dll', 'AdbWinUsbApi.dll', 'NOTICE.txt') { Copy-Item (Join-Path $adbSrc $f) "$dist\adb\" }
Copy-Item (Join-Path $root 'Orb.apk') "$dist\Orb.apk"
if (Test-Path $drvSrc) { Copy-Item -Recurse $drvSrc "$dist\usb_driver" }
Copy-Item (Join-Path $win 'adb-driver-fix.ps1') "$dist\"
Copy-Item (Join-Path $win 'README.txt') "$dist\README.txt"

# 4) Portable ZIP (when portable.txt exists, settings are kept in the data folder next to the exe)
$stage = Join-Path $build "portable\Orb-$version-portable"
if (Test-Path (Split-Path $stage)) { Remove-Item -Recurse -Force (Split-Path $stage) }
Copy-Item -Recurse $dist $stage
Set-Content (Join-Path $stage 'portable.txt') "While this file exists, Orb keeps its settings in the data\ folder here." -Encoding utf8
$zip = Join-Path $rel "Orb-$version-Portable.zip"
Compress-Archive -Path $stage -DestinationPath $zip -CompressionLevel Optimal

# 5) Installer
if (-not $iscc) { throw "Inno Setup (ISCC.exe) not found" }
Push-Location $win
try { Run $iscc /Q "/DAppVersion=$version" "/DSrcDir=$dist" "/DOutDir=$rel" (Join-Path $win 'installer.iss') } finally { Pop-Location }

# 6) APK and readme
Copy-Item (Join-Path $root 'Orb.apk') (Join-Path $rel "Orb-$version.apk")
Copy-Item (Join-Path $win 'README.txt') (Join-Path $rel "README.txt")

Get-ChildItem $rel | ForEach-Object { Write-Host ("{0,-40} {1,10:N1} MB" -f $_.Name, ($_.Length / 1MB)) }
