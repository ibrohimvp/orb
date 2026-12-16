Orb - full manual control of an Android phone camera from your PC
==================================================================

What's included
---------------
Orb-Setup-*.exe       Windows installer (Start menu and desktop shortcuts).
                      No administrator rights needed.
Orb-*-Portable.zip    Runs without installing: unzip and start Orb.exe.
                      Settings are kept in the data\ folder next to it (works from a USB stick).
Orb-*.apk             The phone app (Android 8 or newer).

First-time setup
----------------
1. On the phone: Settings -> About phone -> tap the build / MIUI version 7 times (developer mode).
   Then Additional settings -> Developer options -> turn on "USB debugging".
2. Connect the phone with a USB cable and accept the "Allow USB debugging?" prompt on the phone.
3. Open Orb on the PC. If the phone app is missing, click "Install the Orb app on the phone".
   If the phone blocks installs over USB (Xiaomi does), the APK is copied to the phone's
   Download folder: open Files -> Download -> Orb.apk on the phone, install it and open Orb once.
4. From then on Orb finds the phone by itself and the picture appears.

If the phone is not found
-------------------------
- Use a data cable (not a charge-only one) and make sure USB debugging is on.
- If Windows doesn't recognise the ADB interface: Start menu -> "Orb - Fix ADB driver"
  (portable version: right-click adb-driver-fix.ps1 -> Run with PowerShell).
- Otherwise install usb_driver\android_winusb.inf manually from Device Manager.

Main features
-------------
Lens selection (main, ultra-wide, macro, front), video up to 4K 30 fps, manual ISO and shutter,
manual focus and tap to focus, white balance in Kelvin, zoom, torch, 16 MP JPEG + RAW (DNG),
64 MP photos on the Redmi Note 8 Pro, MP4 recording, histogram, focus peaking, zebra, grid
and presets. The virtual camera (Zoom, Meet, Telegram) needs OBS Studio installed.

Sound: the phone microphone (or a 3.5 mm / USB-C / Bluetooth mic plugged into the phone) is sent
to the PC. You can listen on the PC and record MP4 with sound. To use it as a microphone in
Zoom or Telegram, install the free VB-CABLE driver (button on the Audio page) and pick
"CABLE Output" as the microphone there.
Language: Files -> Language (English, Русский, O'zbekcha).

Shortcuts: Space - photo, G - grid, P - peaking, Z - zebra, R - rotate, T - torch.
Files are saved to Pictures\Orb.
