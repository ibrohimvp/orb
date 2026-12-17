# Orb for iPhone

The iPhone app speaks the same protocol as the Android app, so the same Orb PC program
controls it: ISO, shutter, focus, white balance, zoom, torch, lens choice, photos (JPEG/DNG),
H.264 video and microphone sound.

## How it connects

The app listens on the iPhone's loopback address (TCP 27183 video, 27184 control). The PC
reaches these ports over the USB cable through Apple's usbmuxd, which comes with
Apple Devices / iTunes on Windows. Nothing is open on Wi-Fi.

iOS stops the camera when an app goes to the background, so keep Orb open on the screen.
"Dim screen" turns the screen black to save battery while the camera keeps running.

## Building without a Mac

`.github/workflows/ios.yml` builds an unsigned `Orb.ipa` on a GitHub macOS runner
(XcodeGen + xcodebuild). Download the `Orb-iOS` artifact from the workflow run and install it
with Sideloadly or AltStore, which sign it with your Apple ID. With a free Apple ID the
signature lasts 7 days; install it again after that.

## Building on a Mac

```sh
brew install xcodegen
cd ios
xcodegen generate
open Orb.xcodeproj
```

## Differences from Android

- Focus distance is relative (iOS does not give diopters): 0 = far, 10 = closest.
- Noise reduction, edge enhancement, anti-banding and 64 MP mode are not available.
- Battery temperature is not available; the thermal state is sent instead.
- Lenses: 0 = main, 1 = front, 2 = ultra wide, 3 = telephoto (when the phone has them).
