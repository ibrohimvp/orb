# Orb: run this as administrator when Windows doesn't see the phone's ADB interface ("adb devices" is empty).
# It finds Android interfaces bound to WinUSB that lack the ADB interface GUID, adds the
# DeviceInterfaceGUIDs value and restarts the device.
$ErrorActionPreference = 'Continue'
$principal = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    Start-Process powershell -Verb RunAs -ArgumentList "-ExecutionPolicy Bypass -File `"$PSCommandPath`""
    exit
}
$adbGuid = '{F72FE0D4-CBCB-407D-8814-9ED673D0DD6B}'
$fixed = 0
Get-PnpDevice -PresentOnly | Where-Object { $_.InstanceId -like 'USB\VID_*' } | ForEach-Object {
    $ids = (Get-PnpDeviceProperty -InstanceId $_.InstanceId -KeyName DEVPKEY_Device_HardwareIds -ErrorAction SilentlyContinue).Data
    $compat = (Get-PnpDeviceProperty -InstanceId $_.InstanceId -KeyName DEVPKEY_Device_CompatibleIds -ErrorAction SilentlyContinue).Data
    $all = @($ids) + @($compat) -join ' '
    if ($all -notmatch 'Class_ff&SubClass_42&Prot_01') { return }
    $key = "HKLM:\SYSTEM\CurrentControlSet\Enum\$($_.InstanceId)\Device Parameters"
    if (-not (Test-Path $key)) { New-Item -Path $key -Force | Out-Null }
    $cur = (Get-ItemProperty -Path $key -ErrorAction SilentlyContinue).DeviceInterfaceGUIDs
    if ($cur -contains $adbGuid) { Write-Host "OK: $($_.FriendlyName) ($($_.InstanceId))"; return }
    New-ItemProperty -Path $key -Name DeviceInterfaceGUIDs -PropertyType MultiString -Value @($adbGuid) -Force | Out-Null
    pnputil /restart-device "$($_.InstanceId)" | Out-Null
    Write-Host "Fixed: $($_.FriendlyName) ($($_.InstanceId))"
    $fixed++
}
if ($fixed -eq 0) {
    Write-Host "No ADB interface needed fixing. Make sure the phone is connected and USB debugging is on."
    Write-Host "If Device Manager shows 'ADB Interface' with a yellow mark, install usb_driver\android_winusb.inf from the Orb folder manually."
}
Read-Host "Press Enter to close"
