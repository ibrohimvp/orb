# Builds the Orb APK without Gradle. Output: ..\Orb.apk
# Needs JDK 17 and the Android SDK (platforms\android-34, build-tools\34.0.0) in C:\Users\<you>\Android
# (or set ORB_ANDROID to another folder).
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$android = if ($env:ORB_ANDROID) { $env:ORB_ANDROID } else { Join-Path $env:USERPROFILE 'Android' }
$env:JAVA_HOME = Join-Path $android 'jdk17'
$env:Path = "$env:JAVA_HOME\bin;$env:Path"
$bt = Join-Path $android 'sdk\build-tools\34.0.0'
$jar = Join-Path $android 'sdk\platforms\android-34\android.jar'
$b = Join-Path $root 'build'

function Run($exe) {
    & $exe @args
    if ($LASTEXITCODE -ne 0) { throw "failed: $exe $args" }
}

if (Test-Path $b) { Remove-Item -Recurse -Force $b }
New-Item -ItemType Directory -Force "$b\gen", "$b\classes", "$b\dex" | Out-Null

# 1) Resources and manifest
Run "$bt\aapt2.exe" compile --dir (Join-Path $root 'res') -o "$b\res.zip"
Run "$bt\aapt2.exe" link -o "$b\base.apk" -I $jar --manifest (Join-Path $root 'AndroidManifest.xml') `
    --java "$b\gen" "$b\res.zip"

# 2) Java -> dex
$srcs = @(Get-ChildItem -Recurse (Join-Path $root 'src'), "$b\gen" -Filter *.java | ForEach-Object FullName)
Run javac -nowarn '-Xlint:-options' -encoding UTF-8 -source 8 -target 8 -bootclasspath $jar -d "$b\classes" @srcs
$classes = @(Get-ChildItem -Recurse "$b\classes" -Filter *.class | ForEach-Object FullName)
Run "$bt\d8.bat" --release --min-api 26 --lib $jar --output "$b\dex" @classes

# 3) Add classes.dex to the APK
Add-Type -AssemblyName System.IO.Compression.FileSystem
$zip = [IO.Compression.ZipFile]::Open("$b\base.apk", 'Update')
[IO.Compression.ZipFileExtensions]::CreateEntryFromFile($zip, "$b\dex\classes.dex", 'classes.dex') | Out-Null
$zip.Dispose()
Run "$bt\zipalign.exe" -p -f 4 "$b\base.apk" "$b\aligned.apk"

# 4) Sign. The key is created on the first build; keep it safe, updates must be signed with the same key.
$ks = Join-Path $root 'procam-release.jks'
$pf = Join-Path $root 'keystore-password.txt'
if (-not (Test-Path $ks)) {
    $pw = -join ((48..57) + (65..90) + (97..122) | Get-Random -Count 24 | ForEach-Object { [char]$_ })
    [IO.File]::WriteAllText($pf, $pw)
    Run keytool -genkeypair -keystore $ks -storepass $pw -keypass $pw -alias procam -keyalg RSA -keysize 2048 `
        -validity 10000 -dname "CN=Orb"
}
$pw = [IO.File]::ReadAllText($pf).Trim()
$out = Join-Path $root '..\Orb.apk'
Run "$bt\apksigner.bat" sign --ks $ks --ks-pass "pass:$pw" --out $out "$b\aligned.apk"
Remove-Item "$out.idsig" -ErrorAction SilentlyContinue
Write-Host ("Done: {0} ({1:N0} KB)" -f (Resolve-Path $out), ((Get-Item $out).Length / 1KB))
