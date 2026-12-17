import AVFoundation
import Foundation
import UIKit

/// Video socket packet types, the same as the Android app.
enum Pkt {
    static let config: UInt8 = 1, frame: UInt8 = 2, key: UInt8 = 3, format: UInt8 = 4, audio: UInt8 = 5, audioFmt: UInt8 = 6
}

struct AppStatus: Equatable {
    var key: String
    var args: [String] = []
}

private extension Dictionary where Key == String, Value == Any {
    func str(_ k: String, _ def: String) -> String {
        if let s = self[k] as? String { return s }
        if let n = self[k] as? NSNumber { return n.stringValue }
        return def
    }
    func int(_ k: String, _ def: Int) -> Int {
        if let n = self[k] as? NSNumber { return n.intValue }
        if let s = self[k] as? String, let v = Int(s) { return v }
        return def
    }
    func int64(_ k: String, _ def: Int64) -> Int64 {
        if let n = self[k] as? NSNumber { return n.int64Value }
        if let s = self[k] as? String, let v = Int64(s) { return v }
        return def
    }
    func dbl(_ k: String, _ def: Double) -> Double {
        if let n = self[k] as? NSNumber { return n.doubleValue }
        if let s = self[k] as? String, let v = Double(s) { return v }
        return def
    }
    func bool(_ k: String, _ def: Bool) -> Bool {
        if let n = self[k] as? NSNumber { return n.boolValue }
        if let s = self[k] as? String { return s == "true" || s == "1" }
        return def
    }
}

private extension Data {
    mutating func be32(_ v: Int32) {
        var x = v.bigEndian
        Swift.withUnsafeBytes(of: &x) { append(contentsOf: $0) }
    }
    mutating func be64(_ v: Int64) {
        var x = v.bigEndian
        Swift.withUnsafeBytes(of: &x) { append(contentsOf: $0) }
    }
}

/// The camera server. The PC connects to two TCP ports on the iPhone (through USB):
///   27183 video - H.264 + PCM audio packets: [type:1][...]
///   27184 ctrl  - JSON lines (both ways); files follow a JSON header as raw bytes.
/// The JSON keys and packets are the same as in the Android app, so the PC app works with both.
final class CameraEngine: NSObject, ObservableObject, AVCaptureVideoDataOutputSampleBufferDelegate,
    AVCaptureAudioDataOutputSampleBufferDelegate, AVCapturePhotoCaptureDelegate {

    static let shared = CameraEngine()
    static let videoPort: UInt16 = 27183, ctrlPort: UInt16 = 27184

    @Published var status = AppStatus(key: "starting")
    @Published var pcConnected = false

    private struct Cam {
        let id: String
        let kind: String
        let device: AVCaptureDevice
    }

    private static let restartKeys: Set<String> = ["camera", "width", "height", "fps"]
    private static let audioKeys: Set<String> = ["audio", "mic", "audio_src", "ns", "agc", "stereo"]
    private static let awbPresets: [String: Double] = [
        "incandescent": 2850, "fluorescent": 4000, "warm_fluorescent": 3000, "daylight": 5500,
        "cloudy": 6500, "twilight": 7000, "shade": 7500,
    ]
    /// Focus distance is sent like Android's diopters: 0 = far, maxFocus = closest.
    private static let maxFocus = 10.0

    private let q = DispatchQueue(label: "orb.cam")
    private let videoQ = DispatchQueue(label: "orb.video", qos: .userInteractive)
    private let audioQ = DispatchQueue(label: "orb.audio", qos: .userInteractive)
    private let session = AVCaptureSession()
    private let videoOut = AVCaptureVideoDataOutput()
    private let audioOut = AVCaptureAudioDataOutput()
    private let photoOut = AVCapturePhotoOutput()
    private let encoder = H264Encoder()
    private let audioPipe = AudioPipe()
    private let ctrl = Channel(port: CameraEngine.ctrlPort, name: "ctrl")
    private let video = Channel(port: CameraEngine.videoPort, name: "video")

    // camera state: only on q
    private var s: [String: Any] = CameraEngine.defaults()
    private var cams: [Cam] = []
    private var device: AVCaptureDevice?
    private var videoInput: AVCaptureDeviceInput?
    private var audioInput: AVCaptureDeviceInput?
    private var outputsAdded = false
    private var wantCamera = false
    private var started = false
    private var meterPoint: CGPoint?
    private var afTrigger = false
    private var statusTimer: DispatchSourceTimer?
    private var capturing = false
    private var stillName = "IMG"
    private var encFps = 0
    private var encBitrate = 0
    private var battery = -1
    private var lastBatteryCheck = Date.distantPast

    // media state: under mediaLock (encoder and audio threads)
    private let mediaLock = NSLock()
    private var csd: Data?
    private var encW = 0, encH = 0
    private var audioRate = 0, audioCh = 0
    private var dropping = false
    private var frameCount = 0
    private var fpsStart = Date()
    private var measuredFps = 0.0

    override private init() {
        super.init()
        cams = Self.discover()
        encoder.onOutput = { [weak self] key, pts, data, csd in self?.onEncoded(key, pts, data, csd) }
        audioPipe.onFormat = { [weak self] rate, ch in self?.onAudioFormat(rate, ch) }
        audioPipe.onAudio = { [weak self] pts, data in self?.sendMedia(Pkt.audio, pts, data) }
        ctrl.onOpen = { [weak self] in self?.q.async { self?.ctrlOpened() } }
        ctrl.onClose = { [weak self] in self?.q.async { self?.ctrlClosed() } }
        ctrl.onLine = { [weak self] line in self?.q.async { self?.handle(line) } }
        video.onOpen = { [weak self] in self?.videoOpened() }
        session.automaticallyConfiguresApplicationAudioSession = false
        let nc = NotificationCenter.default
        nc.addObserver(forName: .AVCaptureSessionRuntimeError, object: session, queue: nil) { [weak self] _ in
            self?.q.asyncAfter(deadline: .now() + 1) { self?.reopen() }
        }
        nc.addObserver(forName: .AVCaptureSessionWasInterrupted, object: session, queue: nil) { [weak self] _ in
            self?.q.async { if self?.wantCamera == true { self?.setStatus("camera_busy") } }
        }
        nc.addObserver(forName: .AVCaptureSessionInterruptionEnded, object: session, queue: nil) { [weak self] _ in
            self?.q.async { self?.reopen() }
        }
        nc.addObserver(forName: AVAudioSession.routeChangeNotification, object: nil, queue: nil) { [weak self] _ in
            self?.q.async { self?.routeChanged() }
        }
    }

    static func defaults() -> [String: Any] {
        [
            "camera": "0", "width": 1920, "height": 1080, "fps": 30, "bitrate": 16_000_000,
            "ae": "auto", "iso": 100, "exposure": 16_666_666, "ev": 0, "ae_lock": false,
            "af": "continuous", "focus": 0.0, "awb": "auto", "kelvin": 5500, "tint": 0, "awb_lock": false,
            "zoom": 1.0, "torch": false, "stab": false, "antibanding": "auto", "nr": "fast", "edge": "fast",
            "jpeg_quality": 95, "audio": true, "mic": "", "audio_src": "camcorder", "ns": false, "agc": false,
            "stereo": false,
        ]
    }

    // ------------------------------------------------------------------ lifecycle

    /// Called once the UI is up: asks for permissions and opens the sockets.
    func start() {
        q.async {
            guard !self.started else { return }
            self.started = true
            self.setupAudioSession()
            self.ctrl.start()
            self.video.start()
            self.setStatus("waiting_pc")
            AVCaptureDevice.requestAccess(for: .video) { _ in
                AVCaptureDevice.requestAccess(for: .audio) { _ in
                    self.q.async {
                        if self.wantCamera {
                            self.sendCaps()
                            self.configure()
                        }
                    }
                }
            }
        }
    }

    func appBecameActive() {
        q.async {
            guard self.started else { return }
            self.ctrl.start()
            self.video.start()
            if self.wantCamera && !self.session.isRunning { self.configure() }
        }
    }

    private func reopen() {
        if wantCamera { configure() }
    }

    private func setStatus(_ key: String, _ args: [String] = []) {
        let st = AppStatus(key: key, args: args)
        Task { @MainActor in self.status = st }
    }

    private func ctrlOpened() {
        wantCamera = true
        setStatus("pc_connected")
        Task { @MainActor in self.pcConnected = true }
        sendCaps()
        configure()
    }

    private func ctrlClosed() {
        wantCamera = false
        stopCamera()
        setStatus("pc_disconnected")
        Task { @MainActor in self.pcConnected = false }
    }

    private func stopCamera() {
        statusTimer?.cancel()
        statusTimer = nil
        if let d = device, d.hasTorch, (try? d.lockForConfiguration()) != nil {
            if d.isTorchModeSupported(.off) { d.torchMode = .off }
            d.unlockForConfiguration()
        }
        if session.isRunning { session.stopRunning() }
        session.beginConfiguration()
        if let a = audioInput { session.removeInput(a); audioInput = nil }
        session.commitConfiguration()
        try? AVAudioSession.sharedInstance().setActive(false, options: .notifyOthersOnDeactivation)
        capturing = false
    }

    // ------------------------------------------------------------------ sockets

    private func send(_ o: [String: Any], payload: Data? = nil) {
        guard JSONSerialization.isValidJSONObject(o), var d = try? JSONSerialization.data(withJSONObject: o) else { return }
        d.append(0x0A)
        if let p = payload { d.append(p) }
        ctrl.send(d)
    }

    private func sendMsg(_ type: String, _ msg: String) {
        send(["type": type, "msg": msg])
    }

    private func packet(_ type: UInt8, _ pts: Int64, _ data: Data) -> Data {
        var p = Data(capacity: data.count + 13)
        p.append(type)
        p.be64(pts)
        p.be32(Int32(data.count))
        p.append(data)
        return p
    }

    private func formatPacket(_ type: UInt8, _ a: Int, _ b: Int) -> Data {
        var p = Data(capacity: 9)
        p.append(type)
        p.be32(Int32(a))
        p.be32(Int32(b))
        return p
    }

    private func sendMedia(_ type: UInt8, _ pts: Int64, _ data: Data) {
        guard video.isOpen else { return }
        video.send(packet(type, pts, data))
    }

    private func videoOpened() {
        mediaLock.lock()
        dropping = false
        if encW > 0 { video.send(formatPacket(Pkt.format, encW, encH)) }
        if let c = csd { video.send(packet(Pkt.config, 0, c)) }
        if audioRate > 0 { video.send(formatPacket(Pkt.audioFmt, audioRate, audioCh)) }
        mediaLock.unlock()
        encoder.requestKey()
    }

    private func onEncoded(_ key: Bool, _ pts: Int64, _ data: Data, _ newCsd: Data?) {
        mediaLock.lock()
        defer { mediaLock.unlock() }
        if let c = newCsd, c != csd {
            csd = c
            sendMedia(Pkt.config, pts, c)
        }
        if !key {
            if dropping { return }
            if video.pending > 4_000_000 {   // the PC is not keeping up: skip to the next key frame
                dropping = true
                encoder.requestKey()
                return
            }
        }
        dropping = false
        sendMedia(key ? Pkt.key : Pkt.frame, pts, data)
    }

    private func onAudioFormat(_ rate: Int, _ ch: Int) {
        mediaLock.lock()
        audioRate = rate
        audioCh = ch
        if video.isOpen { video.send(formatPacket(Pkt.audioFmt, rate, ch)) }
        mediaLock.unlock()
    }

    private func sendFile(_ name: String, _ data: Data) {
        send(["type": "file", "name": name, "size": data.count], payload: data)
    }

    // ------------------------------------------------------------------ commands

    private func handle(_ line: String) {
        guard let d = line.data(using: .utf8),
              let c = (try? JSONSerialization.jsonObject(with: d)) as? [String: Any] else {
            sendMsg("error", "Command error: bad JSON")
            return
        }
        switch c.str("cmd", "") {
        case "hello":
            sendCaps()
            sendState()
        case "set":
            var restart = false, audioChanged = false, bitrate = false
            for (k, v) in c where k != "cmd" {
                if let old = s[k] as? NSObject, let nv = v as? NSObject, old.isEqual(nv) { continue }
                s[k] = v
                if Self.restartKeys.contains(k) { restart = true }
                if Self.audioKeys.contains(k) { audioChanged = true }
                if k == "bitrate" { bitrate = true }
                if k == "camera" { meterPoint = nil }
                if k == "af" {
                    if c.str("af", "") == "auto" { afTrigger = true } else { meterPoint = nil }
                }
            }
            if restart || audioChanged {
                configure()
            } else {
                if bitrate {
                    encBitrate = s.int("bitrate", 16_000_000)
                    encoder.setBitrate(encBitrate)
                }
                applySettings()
                sendState()
            }
        case "tap":
            tap(c.dbl("x", 0.5), c.dbl("y", 0.5))
        case "capture":
            capture(raw: c.bool("raw", false))
        case "keyframe":
            encoder.requestKey()
        case "reset_metering":
            meterPoint = nil
            applySettings()
        case "probe":
            sendMsg("error", "probe: not available on iPhone")
        default:
            break
        }
    }

    // ------------------------------------------------------------------ cameras and formats

    private static func discover() -> [Cam] {
        var out: [Cam] = []
        func add(_ id: String, _ kind: String, _ type: AVCaptureDevice.DeviceType, _ pos: AVCaptureDevice.Position) {
            if let d = AVCaptureDevice.default(type, for: .video, position: pos) {
                out.append(Cam(id: id, kind: kind, device: d))
            }
        }
        add("0", "Main", .builtInWideAngleCamera, .back)
        add("1", "Front", .builtInWideAngleCamera, .front)
        add("2", "Ultra wide", .builtInUltraWideCamera, .back)
        add("3", "Tele", .builtInTelephotoCamera, .back)
        return out
    }

    private static func dims(_ f: AVCaptureDevice.Format) -> (Int, Int) {
        let d = CMVideoFormatDescriptionGetDimensions(f.formatDescription)
        return (Int(d.width), Int(d.height))
    }

    private static func isVideoFormat(_ f: AVCaptureDevice.Format) -> Bool {
        let t = CMFormatDescriptionGetMediaSubType(f.formatDescription)
        guard t == kCVPixelFormatType_420YpCbCr8BiPlanarVideoRange || t == kCVPixelFormatType_420YpCbCr8BiPlanarFullRange else {
            return false
        }
        let (w, h) = dims(f)
        return w >= 320 && w <= 3840 && h <= 2160 && w % 2 == 0 && h % 2 == 0
    }

    private static func maxFps(_ f: AVCaptureDevice.Format) -> Double {
        f.videoSupportedFrameRateRanges.map { $0.maxFrameRate }.max() ?? 30
    }

    private static func minFps(_ f: AVCaptureDevice.Format) -> Double {
        f.videoSupportedFrameRateRanges.map { $0.minFrameRate }.min() ?? 1
    }

    private static let fpsChoices = [15, 24, 25, 30, 48, 50, 60, 120, 240]

    /// Format for the size (or the closest size) and fps, and the fps it can really do.
    private static func pickFormat(_ d: AVCaptureDevice, _ w: Int, _ h: Int, _ fps: Int) -> (AVCaptureDevice.Format, Int)? {
        let fmts = d.formats.filter(isVideoFormat)
        guard !fmts.isEmpty else { return nil }
        var pool = fmts.filter { dims($0) == (w, h) }
        if pool.isEmpty {
            let want = Double(w) / Double(max(1, h)), area = Double(w * h)
            let best = fmts.min { a, b in
                func score(_ f: AVCaptureDevice.Format) -> Double {
                    let (fw, fh) = dims(f)
                    return abs(log(Double(fw * fh) / area)) + 4 * abs(Double(fw) / Double(fh) - want)
                }
                return score(a) < score(b)
            }!
            let bd = dims(best)
            pool = fmts.filter { dims($0) == bd }
        }
        let ok = pool.filter { maxFps($0) >= Double(fps) - 0.01 && minFps($0) <= Double(fps) + 0.01 }
        let cand = ok.isEmpty ? pool : ok
        let best = cand.min { a, b in
            func rank(_ f: AVCaptureDevice.Format) -> (Int, Int, Double, Double) {
                let t = CMFormatDescriptionGetMediaSubType(f.formatDescription)
                return (t == kCVPixelFormatType_420YpCbCr8BiPlanarVideoRange ? 0 : 1, f.isVideoBinned ? 1 : 0,
                        maxFps(f), -Double(f.maxISO))
            }
            return rank(a) < rank(b)
        }!
        let real = max(1, min(fps, Int(maxFps(best).rounded(.down))))
        return (best, real)
    }

    private static func ns(_ t: CMTime) -> Int64 {
        let sec = CMTimeGetSeconds(t)
        return sec.isFinite ? Int64((sec * 1e9).rounded()) : 0
    }

    private static func canFocus(_ d: AVCaptureDevice) -> Bool {
        d.isLockingFocusWithCustomLensPositionSupported && d.isFocusModeSupported(.locked)
    }

    /// 35 mm equivalent focal length, from the widest field of view of the lens.
    private static func focalEq(_ d: AVCaptureDevice) -> Double {
        let fov = Double(d.formats.map { $0.videoFieldOfView }.max() ?? 70)
        guard fov > 1 else { return 0 }
        return (34.6 / (2 * tan(fov / 2 * .pi / 180)) * 10).rounded() / 10
    }

    private static func maxPhoto(_ d: AVCaptureDevice) -> (Int, Int) {
        var best = (0, 0)
        for f in d.formats {
            if #available(iOS 16.0, *) {
                for m in f.supportedMaxPhotoDimensions where Int(m.width) * Int(m.height) > best.0 * best.1 {
                    best = (Int(m.width), Int(m.height))
                }
            } else {
                let m = f.highResolutionStillImageDimensions
                if Int(m.width) * Int(m.height) > best.0 * best.1 { best = (Int(m.width), Int(m.height)) }
            }
        }
        return best
    }

    private func capsFor(_ c: Cam) -> [String: Any] {
        let d = c.device
        let fmts = d.formats.filter(Self.isVideoFormat)
        var sizes: [[Int]] = []
        var fpsSet = Set<Int>()
        for f in fmts {
            let (w, h) = Self.dims(f)
            if !sizes.contains([w, h]) { sizes.append([w, h]) }
            for v in Self.fpsChoices where Double(v) <= Self.maxFps(f) + 0.01 && Double(v) >= Self.minFps(f) - 0.01 {
                fpsSet.insert(v)
            }
        }
        sizes.sort { $0[0] * $0[1] < $1[0] * $1[1] }
        let ref = Self.pickFormat(d, 1920, 1080, 30)?.0 ?? d.activeFormat
        let photo = Self.maxPhoto(d)
        let focus = Self.canFocus(d)
        let stab = fmts.contains { $0.isVideoStabilizationModeSupported(.standard) }
        let wbManual = d.isLockingWhiteBalanceWithCustomDeviceGainsSupported
        var o: [String: Any] = [
            "id": c.id, "kind": c.kind, "facing": d.position == .front ? "front" : "back",
            "focal": Self.focalEq(d), "focal_eq": true, "aperture": Double(d.lensAperture),
            "pixels": [photo.0, photo.1], "orientation": d.position == .front ? 270 : 90, "level": 1,
            "manual_sensor": d.isExposureModeSupported(.custom), "manual_post": wbManual,
            "raw": d.position == .back, "logical": false,
            "iso": [Int(ref.minISO.rounded(.up)), Int(ref.maxISO.rounded(.down))],
            "exposure": [Self.ns(ref.minExposureDuration), Self.ns(ref.maxExposureDuration)],
            "min_focus": focus ? Self.maxFocus : 0.0, "focus_calibrated": false,
            "af_modes": focus ? [0, 1, 3, 4] : [0],
            "awb_modes": wbManual ? [0, 1, 2, 3, 4, 5, 6, 7, 8] : [1],
            "nr_modes": [Int](), "edge_modes": [Int](), "stab_modes": stab ? [0, 1] : [0],
            "ev": [Int((d.minExposureTargetBias * 3).rounded(.up)), Int((d.maxExposureTargetBias * 3).rounded(.down))],
            "ev_step": 1.0 / 3.0,
            "zoom": [1.0, Double(min(ref.videoMaxZoomFactor, 10))],
            "flash": d.hasTorch,
            "video_sizes": sizes,
            "fps_ranges": fpsSet.sorted().map { [$0, $0] },
        ]
        if photo.0 > 0 { o["jpeg_max"] = [photo.0, photo.1] }
        return o
    }

    private func sendCaps() {
        let v = ProcessInfo.processInfo.operatingSystemVersion
        let ver = v.patchVersion > 0 ? "\(v.majorVersion).\(v.minorVersion).\(v.patchVersion)" : "\(v.majorVersion).\(v.minorVersion)"
        send([
            "type": "caps", "cameras": cams.map(capsFor), "model": DeviceInfo.modelName, "platform": "ios",
            "ios": ver, "mics": micList(), "mic_allowed": micAllowed(),
        ])
    }

    private func sendState() {
        var o = s
        o["type"] = "state"
        o["open"] = device != nil && session.isRunning
        o["jpeg_ok"] = true
        o["raw_ok"] = !photoOut.availableRawPhotoPixelFormatTypes.isEmpty
        mediaLock.lock()
        o["enc_w"] = encW
        o["enc_h"] = encH
        mediaLock.unlock()
        send(o)
    }

    // ------------------------------------------------------------------ audio

    private func micAllowed() -> Bool {
        AVCaptureDevice.authorizationStatus(for: .audio) == .authorized
    }

    private func setupAudioSession() {
        let av = AVAudioSession.sharedInstance()
        try? av.setCategory(.playAndRecord, mode: .videoRecording, options: [.mixWithOthers, .defaultToSpeaker])
    }

    private func micList() -> [[String: Any]] {
        let av = AVAudioSession.sharedInstance()
        var out: [[String: Any]] = []
        for p in av.availableInputs ?? [] {
            var t = "other"
            switch p.portType {
            case .builtInMic: t = "builtin"
            case .headsetMic: t = "wired"
            case .usbAudio: t = "usb"
            case .bluetoothHFP: t = "bluetooth"
            case .lineIn: t = "wired"
            default: t = "other"
            }
            let stereo = p.portType == .builtInMic || (p.channels?.count ?? 1) >= 2
            out.append(["id": p.uid, "type": t, "name": p.portName, "stereo": stereo])
        }
        return out
    }

    private func routeChanged() {
        guard wantCamera else { return }
        send(["type": "mics", "mics": micList()])
    }

    /// Adds or removes the microphone input (inside a session configuration block).
    private func configureAudioLocked() {
        let want = wantCamera && s.bool("audio", true)
        if want && !micAllowed() {
            if let a = audioInput { session.removeInput(a); audioInput = nil }
            sendMsg("error", "No microphone permission. Open Orb on the phone and allow it.")
            return
        }
        guard want else {
            if let a = audioInput { session.removeInput(a); audioInput = nil }
            mediaLock.lock()
            audioRate = 0
            mediaLock.unlock()
            return
        }
        let av = AVAudioSession.sharedInstance()
        let src = s.str("audio_src", "camcorder")
        var mode: AVAudioSession.Mode = .videoRecording
        if s.bool("ns", false) || s.bool("agc", false) || src == "voice" {
            mode = .voiceChat
        } else if src == "raw" || src == "mic" {
            mode = .measurement
        }
        try? av.setCategory(.playAndRecord, mode: mode, options: [.mixWithOthers, .defaultToSpeaker])
        try? av.setPreferredSampleRate(AudioPipe.rate)
        try? av.setActive(true)
        let micId = s.str("mic", "")
        let port = (av.availableInputs ?? []).first { $0.uid == micId }
        try? av.setPreferredInput(port)
        if audioInput == nil, let mic = AVCaptureDevice.default(for: .audio),
           let inp = try? AVCaptureDeviceInput(device: mic), session.canAddInput(inp) {
            session.addInput(inp)
            audioInput = inp
        }
        if #available(iOS 18.0, *), let inp = audioInput {
            let m: AVCaptureMultichannelAudioMode = s.bool("stereo", false) ? .stereo : .none
            if inp.isMultichannelAudioModeSupported(m) { inp.multichannelAudioMode = m }
        }
        audioQ.async { self.audioPipe.reset() }
    }

    // ------------------------------------------------------------------ camera

    private func configure() {
        guard wantCamera else { return }
        guard AVCaptureDevice.authorizationStatus(for: .video) == .authorized else {
            sendMsg("error", "No camera permission. Open Orb on the phone and allow it.")
            setStatus("no_camera_perm")
            return
        }
        let id = s.str("camera", "0")
        guard let cam = cams.first(where: { $0.id == id }) ?? cams.first else {
            sendMsg("error", "Camera could not be opened: \(id)")
            return
        }
        if cam.id != id { s["camera"] = cam.id }
        let d = cam.device
        guard let picked = Self.pickFormat(d, s.int("width", 1920), s.int("height", 1080), s.int("fps", 30)) else {
            sendMsg("error", "Camera could not be opened: no video format")
            return
        }
        let (fmt, fps) = picked
        session.beginConfiguration()
        if videoInput?.device != d {
            if let old = videoInput { session.removeInput(old) }
            videoInput = nil
            do {
                let inp = try AVCaptureDeviceInput(device: d)
                if session.canAddInput(inp) {
                    session.addInput(inp)
                    videoInput = inp
                }
            } catch {
                sendMsg("error", "Camera could not be opened: \(error.localizedDescription)")
            }
        }
        configureAudioLocked()
        if !outputsAdded {
            videoOut.videoSettings = [kCVPixelBufferPixelFormatTypeKey as String: kCVPixelFormatType_420YpCbCr8BiPlanarVideoRange]
            videoOut.alwaysDiscardsLateVideoFrames = true
            videoOut.setSampleBufferDelegate(self, queue: videoQ)
            audioOut.setSampleBufferDelegate(self, queue: audioQ)
            if session.canAddOutput(videoOut) { session.addOutput(videoOut) }
            if session.canAddOutput(audioOut) { session.addOutput(audioOut) }
            if session.canAddOutput(photoOut) { session.addOutput(photoOut) }
            outputsAdded = true
        }
        if (try? d.lockForConfiguration()) != nil {
            d.activeFormat = fmt
            if fmt.isVideoHDRSupported {
                d.automaticallyAdjustsVideoHDREnabled = false
                d.isVideoHDREnabled = false
            }
            if d.isLowLightBoostSupported { d.automaticallyEnablesLowLightBoostWhenAvailable = false }
            if d.isSmoothAutoFocusSupported { d.isSmoothAutoFocusEnabled = true }
            d.unlockForConfiguration()
        }
        for out in [videoOut as AVCaptureOutput, photoOut] {
            guard let c = out.connection(with: .video) else { continue }
            if #available(iOS 17.0, *) {
                if c.isVideoRotationAngleSupported(0) { c.videoRotationAngle = 0 }
            } else if c.isVideoOrientationSupported {
                c.videoOrientation = .landscapeRight
            }
            if c.isVideoMirroringSupported {
                c.automaticallyAdjustsVideoMirroring = false
                c.isVideoMirrored = false
            }
        }
        session.commitConfiguration()
        if #available(iOS 16.0, *) {
            if let m = fmt.supportedMaxPhotoDimensions.max(by: { Int($0.width) * Int($0.height) < Int($1.width) * Int($1.height) }) {
                photoOut.maxPhotoDimensions = m
            }
        }
        device = videoInput?.device
        let (w, h) = Self.dims(fmt)
        s["width"] = w
        s["height"] = h
        s["fps"] = fps
        let bitrate = s.int("bitrate", 16_000_000)
        mediaLock.lock()
        let sizeChanged = w != encW || h != encH
        mediaLock.unlock()
        if sizeChanged || fps != encFps {
            encoder.configure(width: w, height: h, fps: fps, bitrate: bitrate)
            encFps = fps
            encBitrate = bitrate
            mediaLock.lock()
            encW = w
            encH = h
            csd = nil
            dropping = false
            if video.isOpen { video.send(formatPacket(Pkt.format, w, h)) }
            mediaLock.unlock()
        } else if bitrate != encBitrate {
            encBitrate = bitrate
            encoder.setBitrate(bitrate)
        }
        applySettings()
        if !session.isRunning { session.startRunning() }
        startStatusTimer()
        sendState()
        setStatus("streaming", ["\(w)×\(h)", "\(fps)"])
    }

    private func setFrameDuration(_ d: AVCaptureDevice, fps: Int, exposureNs: Int64) {
        let ranges = d.activeFormat.videoSupportedFrameRateRanges
        guard !ranges.isEmpty else { return }
        var dur = CMTime(value: 1, timescale: CMTimeScale(max(1, fps)))
        if exposureNs > 0 {
            let e = CMTime(value: exposureNs, timescale: 1_000_000_000)
            if CMTimeCompare(e, dur) > 0 { dur = e }
        }
        var lo = ranges[0].minFrameDuration, hi = ranges[0].maxFrameDuration
        for r in ranges {
            if CMTimeCompare(r.minFrameDuration, lo) < 0 { lo = r.minFrameDuration }
            if CMTimeCompare(r.maxFrameDuration, hi) > 0 { hi = r.maxFrameDuration }
        }
        if CMTimeCompare(dur, lo) < 0 { dur = lo }
        if CMTimeCompare(dur, hi) > 0 { dur = hi }
        if CMTimeCompare(d.activeVideoMinFrameDuration, dur) != 0 { d.activeVideoMinFrameDuration = dur }
        if CMTimeCompare(d.activeVideoMaxFrameDuration, dur) != 0 { d.activeVideoMaxFrameDuration = dur }
    }

    private func clampGains(_ d: AVCaptureDevice, _ g: AVCaptureDevice.WhiteBalanceGains) -> AVCaptureDevice.WhiteBalanceGains {
        let mx = d.maxWhiteBalanceGain
        func c(_ v: Float) -> Float { v.isFinite ? max(1, min(mx, v)) : 1 }
        return AVCaptureDevice.WhiteBalanceGains(redGain: c(g.redGain), greenGain: c(g.greenGain), blueGain: c(g.blueGain))
    }

    private func applySettings() {
        guard let d = device, (try? d.lockForConfiguration()) != nil else { return }
        defer { d.unlockForConfiguration() }
        let fps = s.int("fps", 30)
        let center = CGPoint(x: 0.5, y: 0.5)

        // --- exposure
        if s.str("ae", "auto") == "manual" && d.isExposureModeSupported(.custom) {
            let f = d.activeFormat
            var ex = s.int64("exposure", 16_666_666)
            ex = max(Self.ns(f.minExposureDuration), min(Self.ns(f.maxExposureDuration), ex))
            setFrameDuration(d, fps: fps, exposureNs: ex)
            ex = min(ex, Self.ns(d.activeVideoMaxFrameDuration))
            let iso = max(f.minISO, min(f.maxISO, Float(s.int("iso", 100))))
            d.setExposureModeCustom(duration: CMTime(value: ex, timescale: 1_000_000_000), iso: iso, completionHandler: nil)
        } else {
            setFrameDuration(d, fps: fps, exposureNs: 0)
            if d.isExposurePointOfInterestSupported { d.exposurePointOfInterest = meterPoint ?? center }
            let mode: AVCaptureDevice.ExposureMode = s.bool("ae_lock", false) ? .locked : .continuousAutoExposure
            if d.isExposureModeSupported(mode) { d.exposureMode = mode }
            let bias = max(d.minExposureTargetBias, min(d.maxExposureTargetBias, Float(s.int("ev", 0)) / 3))
            if abs(d.exposureTargetBias - bias) > 0.001 { d.setExposureTargetBias(bias, completionHandler: nil) }
        }

        // --- torch
        if d.hasTorch {
            let m: AVCaptureDevice.TorchMode = s.bool("torch", false) ? .on : .off
            if d.isTorchModeSupported(m) && (m == .off || d.isTorchAvailable) && d.torchMode != m { d.torchMode = m }
        }

        // --- focus
        if Self.canFocus(d) {
            switch s.str("af", "continuous") {
            case "manual":
                let pos = Float(1 - max(0, min(Self.maxFocus, s.dbl("focus", 0))) / Self.maxFocus)
                if d.focusMode != .locked || abs(d.lensPosition - pos) > 0.0005 {
                    d.setFocusModeLocked(lensPosition: pos, completionHandler: nil)
                }
            case "auto":
                if afTrigger {
                    afTrigger = false
                    if d.isFocusPointOfInterestSupported { d.focusPointOfInterest = meterPoint ?? center }
                    if d.isFocusModeSupported(.autoFocus) { d.focusMode = .autoFocus }
                }
            default:
                if d.isFocusPointOfInterestSupported { d.focusPointOfInterest = meterPoint ?? center }
                if d.isFocusModeSupported(.continuousAutoFocus) { d.focusMode = .continuousAutoFocus }
            }
        }

        // --- white balance
        let awb = s.str("awb", "auto")
        let preset = Self.awbPresets[awb]
        if d.isLockingWhiteBalanceWithCustomDeviceGainsSupported && (awb == "manual" || preset != nil) {
            let k = Float(preset ?? s.dbl("kelvin", 5500))
            let tint = awb == "manual" ? Float(s.dbl("tint", 0) * 3) : 0
            let g = clampGains(d, d.deviceWhiteBalanceGains(for: AVCaptureDevice.WhiteBalanceTemperatureAndTintValues(temperature: k, tint: tint)))
            d.setWhiteBalanceModeLocked(with: g, completionHandler: nil)
        } else {
            let mode: AVCaptureDevice.WhiteBalanceMode = s.bool("awb_lock", false) ? .locked : .continuousAutoWhiteBalance
            if d.isWhiteBalanceModeSupported(mode) && d.whiteBalanceMode != mode { d.whiteBalanceMode = mode }
        }

        // --- zoom
        let zmax = min(d.maxAvailableVideoZoomFactor, 10)
        let z = max(d.minAvailableVideoZoomFactor, min(zmax, CGFloat(s.dbl("zoom", 1))))
        if abs(d.videoZoomFactor - z) > 0.001 { d.videoZoomFactor = z }

        // --- stabilization
        if let c = videoOut.connection(with: .video), c.isVideoStabilizationSupported {
            let m: AVCaptureVideoStabilizationMode = s.bool("stab", false) ? .standard : .off
            if c.preferredVideoStabilizationMode != m { c.preferredVideoStabilizationMode = m }
        }
    }

    private func tap(_ x: Double, _ y: Double) {
        guard let d = device else { return }
        meterPoint = CGPoint(x: max(0, min(1, x)), y: max(0, min(1, y)))
        if Self.canFocus(d) && s.str("af", "continuous") != "manual" {
            s["af"] = "auto"
            afTrigger = true
        }
        applySettings()
        sendState()
    }

    // ------------------------------------------------------------------ live status

    private func startStatusTimer() {
        guard statusTimer == nil else { return }
        let t = DispatchSource.makeTimerSource(queue: q)
        t.schedule(deadline: .now() + 0.25, repeating: 0.25)
        t.setEventHandler { [weak self] in self?.sendStatus() }
        t.resume()
        statusTimer = t
    }

    private func sendStatus() {
        guard let d = device, session.isRunning else { return }
        if Date().timeIntervalSince(lastBatteryCheck) > 5 {
            lastBatteryCheck = Date()
            Task { @MainActor in
                UIDevice.current.isBatteryMonitoringEnabled = true
                let lvl = UIDevice.current.batteryLevel
                self.q.async { self.battery = lvl < 0 ? -1 : Int((lvl * 100).rounded()) }
            }
        }
        mediaLock.lock()
        let fps = measuredFps
        mediaLock.unlock()
        var o: [String: Any] = [
            "type": "status",
            "iso": Int(d.iso.rounded()),
            "exposure": Self.ns(d.exposureDuration),
            "ae_state": d.isAdjustingExposure ? 1 : 2,
            "fps": (fps * 10).rounded() / 10,
            "battery": battery,
            "zoom": Double(d.videoZoomFactor),
        ]
        switch ProcessInfo.processInfo.thermalState {
        case .nominal: o["thermal"] = "nominal"
        case .fair: o["thermal"] = "fair"
        case .serious: o["thermal"] = "serious"
        case .critical: o["thermal"] = "critical"
        @unknown default: break
        }
        if Self.canFocus(d) {
            o["focus"] = (Double(1 - d.lensPosition) * Self.maxFocus * 1000).rounded() / 1000
            if s.str("af", "continuous") != "manual" { o["af_state"] = d.isAdjustingFocus ? 1 : 2 }
        }
        let g = d.deviceWhiteBalanceGains
        if g.redGain.isFinite && g.greenGain.isFinite && g.blueGain.isFinite && g.redGain >= 1 && g.greenGain >= 1 && g.blueGain >= 1 {
            o["gains"] = [Double(g.redGain), Double(g.greenGain), Double(g.blueGain)]
            let tt = d.temperatureAndTintValues(for: clampGains(d, g))
            if tt.temperature.isFinite { o["cct"] = Int(tt.temperature.rounded()) }
        }
        send(o)
    }

    // ------------------------------------------------------------------ frames

    func captureOutput(_ output: AVCaptureOutput, didOutput sampleBuffer: CMSampleBuffer, from connection: AVCaptureConnection) {
        if output === videoOut {
            mediaLock.lock()
            frameCount += 1
            let now = Date()
            let dt = now.timeIntervalSince(fpsStart)
            if dt >= 1 {
                measuredFps = Double(frameCount) / dt
                frameCount = 0
                fpsStart = now
            }
            mediaLock.unlock()
            if video.isOpen { encoder.encode(sampleBuffer) }
        } else if output === audioOut {
            if video.isOpen { audioPipe.process(sampleBuffer) }
        }
    }

    // ------------------------------------------------------------------ photo

    private func capture(raw: Bool) {
        guard device != nil, session.isRunning else {
            sendMsg("error", "Camera is not open")
            return
        }
        if capturing {
            sendMsg("error", "Previous photo is not finished yet")
            return
        }
        let quality = Double(max(50, min(100, s.int("jpeg_quality", 95)))) / 100
        let jpeg: [String: Any] = [AVVideoCodecKey: AVVideoCodecType.jpeg, AVVideoCompressionPropertiesKey: [AVVideoQualityKey: quality]]
        var settings: AVCapturePhotoSettings
        let rawType = photoOut.availableRawPhotoPixelFormatTypes.first { !AVCapturePhotoOutput.isAppleProRAWPixelFormat($0) }
        if raw, let rt = rawType {
            settings = AVCapturePhotoSettings(rawPixelFormatType: rt, processedFormat: jpeg)
        } else {
            if raw { sendMsg("info", "RAW is not available with these settings, JPEG only") }
            settings = AVCapturePhotoSettings(format: jpeg)
        }
        if photoOut.supportedFlashModes.contains(.off) { settings.flashMode = .off }
        if #available(iOS 16.0, *) { settings.maxPhotoDimensions = photoOut.maxPhotoDimensions }
        let f = DateFormatter()
        f.locale = Locale(identifier: "en_US_POSIX")
        f.dateFormat = "yyyyMMdd_HHmmss"
        stillName = "IMG_" + f.string(from: Date())
        capturing = true
        sendMsg("info", "Taking photo...")
        photoOut.capturePhoto(with: settings, delegate: self)
    }

    func photoOutput(_ output: AVCapturePhotoOutput, didFinishProcessingPhoto photo: AVCapturePhoto, error: Error?) {
        if let error {
            q.async { self.sendMsg("error", "Photo failed: \(error.localizedDescription)") }
            return
        }
        guard let data = photo.fileDataRepresentation() else { return }
        let ext = photo.isRawPhoto ? "dng" : "jpg"
        q.async { self.sendFile("\(self.stillName).\(ext)", data) }
    }

    func photoOutput(_ output: AVCapturePhotoOutput, didFinishCaptureFor resolvedSettings: AVCaptureResolvedPhotoSettings, error: Error?) {
        q.async { self.capturing = false }
    }
}
