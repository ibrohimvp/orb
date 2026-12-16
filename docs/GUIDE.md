# Orb user guide

## First-time setup

1. On the phone, turn on developer mode: Settings → About phone → tap the build (MIUI) version 7 times.
   Then turn on **USB debugging** in Developer options.
2. Connect the phone with a USB data cable and accept the "Allow USB debugging?" prompt on the phone.
3. Install and open Orb on the PC (`Orb-Setup-<version>.exe`, or unzip the portable version and run `Orb.exe`).
4. If the phone app is missing, click **Files → Install the Orb app on the phone**. Some phones (Xiaomi/MIUI)
   block installs over USB; Orb then copies the APK to the phone's `Download` folder. Open it on the phone,
   install it and open Orb once to grant camera and microphone access.
5. From then on Orb finds the phone by itself, forwards the ports and starts the camera service on the phone.

You can close the Orb screen on the phone or turn the screen off; the camera keeps running in the background.
Only one PC app is connected at a time: opening a second one takes the connection over.

### If the phone is not found

- Use a data cable (not a charge-only one) and make sure USB debugging is on.
- If Windows doesn't recognise the ADB interface, run **Start → Orb - Fix ADB driver**
  (portable version: right-click `adb-driver-fix.ps1` → Run with PowerShell).
- Otherwise install `usb_driver\android_winusb.inf` manually from Device Manager.

## Controls

| Area | What it does |
|---|---|
| Lens | Main, ultra-wide, macro or front camera (the lens pill under the picture, or Camera → Lens) |
| Resolution / FPS / Bitrate | Up to 3840×2160 (4K) and 30 fps on the main camera |
| Exposure | Auto (EV −4…+2, lock) or manual (ISO 100–3200, shutter 1/10000 s – 32 s). Switching to manual starts from the current auto values |
| Anti-flicker | Against light flicker: pick 50 Hz or 60 Hz to match your mains frequency |
| Focus | Continuous auto, tap to focus (click the picture) or manual (distance is approximate) |
| White balance | Auto, presets, or Kelvin (2000–10000 K) + tint. Lower Kelvin makes the picture bluer, higher makes it warmer |
| Zoom and more | Zoom (up to 10× digital on the main camera), torch, stabilization, noise reduction, sharpening |
| Photo | `Space` or the white button: 16 MP JPEG. **RAW** adds a DNG. **64MP** takes a 9248×6936 photo (2–3 s, 15–45 MB) |
| Video | The red button records the phone's stream to MP4 without quality loss |
| View | Grid (G), focus peaking (P), zebra (Z), rotate (R), mirror, histogram |
| Presets | Save the current settings under a name and bring them back with one click |

Click a value in the bottom bar (ISO, shutter, focus, zoom, white balance) to open a dial: use the mouse
wheel, drag, or the arrow keys.

Files go to `Pictures\Orb` (change it on the Files page).

## About 64 MP

Android's public camera API gives third-party apps 16 MP. Orb turns on Xiaomi's hidden "remosaic" setting to use
the sensor's real 64 MP mode. It only helps on the main camera in good light; in the dark the 16 MP photo is cleaner.

## Sound (Audio page)

The phone microphone is sent to the PC over USB. On the Audio page you can choose the microphone (built-in,
3.5 mm wired, USB-C or Bluetooth), the processing type, stereo, noise suppression and automatic gain, plus gain
and mute on the PC, listening on the PC and recording sound into the MP4. The microphone icon in the bottom bar
shows the level.

To use the phone as a microphone in Zoom or Telegram, install the free VB-CABLE driver
(Audio → "Get VB-CABLE (free)"), restart Orb and turn on **Send to virtual microphone**.
In the other app, choose **CABLE Output** as the microphone.

## Virtual camera (Zoom, Meet, Telegram)

View → **Virtual camera** uses the OBS Studio virtual camera driver. Install OBS Studio first if you don't have it.

## Language

Files → Language: English (default), Русский, O'zbekcha. The language changes after Orb restarts.
The phone app follows the phone's own language.

## Shortcuts

| Key | Action |
|---|---|
| Space | Take a photo |
| Ctrl+R | Start / stop recording |
| G / P / Z | Grid / focus peaking / zebra |
| R | Rotate |
| T | Torch |
| F11 | Full screen |
| Esc | Close the open panel |

## Updating the phone app

Build it with `powershell -ExecutionPolicy Bypass -File android\build.ps1` (output: `Orb.apk`), or download the APK
from Releases. If the phone blocks installs over USB, copy the APK to the phone and install it from the Files app.
Updates must be signed with the same key as the installed app.
