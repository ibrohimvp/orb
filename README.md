<p align="center">
  <img src="docs/logo.png" width="128" alt="Orb logo">
</p>

<h1 align="center">Orb</h1>

<p align="center">
  Use your Android phone as a fully manual PC camera and microphone over USB.
</p>

<p align="center">
  <img src="docs/screenshot.png" alt="Orb on Windows" width="900">
</p>

Orb connects an Android phone to a Windows PC over USB and gives you every camera setting from the desktop:
lens, ISO, shutter, focus, white balance, zoom and more. It was built and tested on a Redmi Note 8 Pro and
works on other Android 8+ phones with Camera2 support.

## Features

- **Lenses:** main, ultra-wide, macro and front camera
- **Video:** H.264 stream up to 4K 30 fps over adb forward, with low latency
- **Manual control:** ISO, shutter, EV, focus (including tap to focus), white balance in Kelvin with tint, zoom, torch, stabilization
- **Photos:** 16 MP JPEG + RAW (DNG); 64 MP (9248×6936) mode on Xiaomi/MediaTek phones
- **Recording:** MP4 without re-encoding, with sound
- **Viewing aids:** histogram, focus peaking, zebra, grid, rotate, mirror
- **Sound:** phone microphone to the PC with level meter, gain, mute and listen-on-PC
- **External mics:** pick a 3.5 mm, USB-C or Bluetooth mic plugged into the phone; noise suppression and automatic gain
- **Virtual devices:** virtual microphone (via the free VB-CABLE driver) and virtual camera (via the OBS virtual camera driver)
- **Presets**, and the interface in English (default), Russian and Uzbek

## Download

Get the latest build from [Releases](../../releases):

| File | What it is |
|---|---|
| `Orb-Setup-<version>.exe` | Windows installer (no administrator rights needed) |
| `Orb-<version>-Portable.zip` | Portable version: unzip and run `Orb.exe` |
| `Orb-<version>.apk` | The phone app (Android 8+) |

Setup and usage are described in the [user guide](docs/GUIDE.md).

## Project layout

| Folder | Contents |
|---|---|
| `android/` | Phone app (Java, Camera2, MediaCodec, AudioRecord). Built without Gradle: `android/build.ps1` |
| `pc/` | Desktop app (Python 3.12, PySide6, PyAV, numpy, pyvirtualcam, sounddevice). Translations: `pc/i18n.py` |
| `windows/` | Windows packaging: PyInstaller, portable ZIP, Inno Setup installer |
| `docs/` | User guide and images |

## Building from source

```powershell
# Desktop app
python -m venv pc\.venv
pc\.venv\Scripts\pip install -r pc\requirements.txt
pc\.venv\Scripts\python pc\orb.py

# Phone app (needs JDK 17 and Android SDK build-tools 34)
powershell -ExecutionPolicy Bypass -File android\build.ps1

# Windows installer and portable version (needs PyInstaller and Inno Setup 6)
powershell -ExecutionPolicy Bypass -File windows\build.ps1
```

The first run of `android\build.ps1` creates a signing key (`android\procam-release.jks` and
`android\keystore-password.txt`). Keep both safe and never commit them: app updates must be signed with the same key.

USB debugging must be enabled on the phone.

## Protocol

- `localabstract:procam_video` → `tcp:27183`: packets `[type][int64 pts][int32 len][data]`, where type is
  1 H.264 config, 2 frame, 3 key frame, 4 size (`[int32 w][int32 h]`), 5 audio (PCM16, 20 ms),
  6 audio format (`[int32 rate][int32 channels]`)
- `localabstract:procam_ctrl` → `tcp:27184`: JSON lines in both directions (`caps`, `state`, `status`, `set`, `tap`, `capture`, ...)

## License

[GNU GPL v3](LICENSE). Third-party components keep their own licenses: PySide6 (LGPL-3.0), PyAV (BSD-3) and
FFmpeg (LGPL), numpy (BSD-3), pyvirtualcam (GPL-2.0), sounddevice (MIT) and PortAudio (MIT),
Android platform-tools/adb (Apache-2.0).
