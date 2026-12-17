import CoreMedia
import Foundation
import VideoToolbox

/// Hardware H.264 encoder. Output is Annex B (start codes), like Android's MediaCodec, so the PC
/// side decodes and records it unchanged. No B-frames: decode order equals display order.
final class H264Encoder {
    private var sess: VTCompressionSession?
    private let lock = NSLock()
    private var width = 0, height = 0
    private var forceKey = true

    /// (key frame, pts in microseconds, Annex B frame, SPS+PPS on key frames)
    var onOutput: ((Bool, Int64, Data, Data?) -> Void)?

    func configure(width w: Int, height h: Int, fps: Int, bitrate: Int) {
        lock.lock()
        defer { lock.unlock() }
        invalidateLocked()
        var out: VTCompressionSession?
        let st = VTCompressionSessionCreate(allocator: kCFAllocatorDefault, width: Int32(w), height: Int32(h),
                                            codecType: kCMVideoCodecType_H264, encoderSpecification: nil,
                                            imageBufferAttributes: nil, compressedDataAllocator: nil,
                                            outputCallback: nil, refcon: nil, compressionSessionOut: &out)
        guard st == noErr, let s = out else { return }
        let f = max(1, fps)
        VTSessionSetProperty(s, key: kVTCompressionPropertyKey_RealTime, value: kCFBooleanTrue)
        VTSessionSetProperty(s, key: kVTCompressionPropertyKey_ProfileLevel, value: kVTProfileLevel_H264_High_AutoLevel)
        VTSessionSetProperty(s, key: kVTCompressionPropertyKey_AllowFrameReordering, value: kCFBooleanFalse)
        VTSessionSetProperty(s, key: kVTCompressionPropertyKey_MaxKeyFrameInterval, value: NSNumber(value: f * 2))
        VTSessionSetProperty(s, key: kVTCompressionPropertyKey_MaxKeyFrameIntervalDuration, value: NSNumber(value: 2))
        VTSessionSetProperty(s, key: kVTCompressionPropertyKey_ExpectedFrameRate, value: NSNumber(value: f))
        Self.setRate(s, bitrate)
        VTCompressionSessionPrepareToEncodeFrames(s)
        sess = s
        width = w
        height = h
        forceKey = true
    }

    func setBitrate(_ bitrate: Int) {
        lock.lock()
        defer { lock.unlock() }
        if let s = sess { Self.setRate(s, bitrate) }
    }

    private static func setRate(_ s: VTCompressionSession, _ bitrate: Int) {
        let b = max(500_000, bitrate)
        VTSessionSetProperty(s, key: kVTCompressionPropertyKey_AverageBitRate, value: NSNumber(value: b))
        let limits = [NSNumber(value: b / 8 * 3 / 2), NSNumber(value: 1)] as CFArray
        VTSessionSetProperty(s, key: kVTCompressionPropertyKey_DataRateLimits, value: limits)
    }

    func requestKey() {
        lock.lock()
        forceKey = true
        lock.unlock()
    }

    func invalidate() {
        lock.lock()
        defer { lock.unlock() }
        invalidateLocked()
    }

    private func invalidateLocked() {
        if let s = sess {
            VTCompressionSessionCompleteFrames(s, untilPresentationTimeStamp: .invalid)
            VTCompressionSessionInvalidate(s)
        }
        sess = nil
        width = 0
        height = 0
    }

    func encode(_ sb: CMSampleBuffer) {
        lock.lock()
        let s = sess
        let w = width, h = height
        var props: CFDictionary?
        if forceKey && s != nil {
            forceKey = false
            props = [kVTEncodeFrameOptionKey_ForceKeyFrame as String: true] as CFDictionary
        }
        lock.unlock()
        guard let s, let pb = CMSampleBufferGetImageBuffer(sb),
              CVPixelBufferGetWidth(pb) == w, CVPixelBufferGetHeight(pb) == h else { return }
        let pts = CMSampleBufferGetPresentationTimeStamp(sb)
        VTCompressionSessionEncodeFrame(s, imageBuffer: pb, presentationTimeStamp: pts, duration: .invalid,
                                        frameProperties: props, infoFlagsOut: nil) { [weak self] status, _, out in
            guard status == noErr, let out else { return }
            self?.handle(out)
        }
    }

    private func handle(_ sb: CMSampleBuffer) {
        guard CMSampleBufferDataIsReady(sb) else { return }
        var key = true
        if let arr = CMSampleBufferGetSampleAttachmentsArray(sb, createIfNecessary: false) as NSArray?,
           let a = arr.firstObject as? NSDictionary,
           let notSync = a[kCMSampleAttachmentKey_NotSync] as? Bool {
            key = !notSync
        }
        var nalLen: Int32 = 4
        var csd: Data?
        if key, let fd = CMSampleBufferGetFormatDescription(sb) {
            var count = 0
            CMVideoFormatDescriptionGetH264ParameterSetAtIndex(fd, parameterSetIndex: 0, parameterSetPointerOut: nil,
                                                               parameterSetSizeOut: nil, parameterSetCountOut: &count,
                                                               nalUnitHeaderLengthOut: &nalLen)
            var d = Data()
            for i in 0..<count {
                var p: UnsafePointer<UInt8>?
                var sz = 0
                let st = CMVideoFormatDescriptionGetH264ParameterSetAtIndex(fd, parameterSetIndex: i,
                                                                            parameterSetPointerOut: &p,
                                                                            parameterSetSizeOut: &sz,
                                                                            parameterSetCountOut: nil,
                                                                            nalUnitHeaderLengthOut: nil)
                if st == noErr, let p {
                    d.append(contentsOf: [0, 0, 0, 1])
                    d.append(p, count: sz)
                }
            }
            if !d.isEmpty { csd = d }
        }
        guard let bb = CMSampleBufferGetDataBuffer(sb) else { return }
        let total = CMBlockBufferGetDataLength(bb)
        guard total > 0 else { return }
        var raw = Data(count: total)
        let copied = raw.withUnsafeMutableBytes { (dst: UnsafeMutableRawBufferPointer) -> OSStatus in
            CMBlockBufferCopyDataBytes(bb, atOffset: 0, dataLength: total, destination: dst.baseAddress!)
        }
        guard copied == kCMBlockBufferNoErr else { return }
        // length-prefixed NAL units -> start codes
        let n = Int(nalLen > 0 ? nalLen : 4)
        var out = Data(capacity: total + 32)
        raw.withUnsafeBytes { (b: UnsafeRawBufferPointer) in
            var i = 0
            while i + n <= total {
                var len = 0
                for k in 0..<n { len = (len << 8) | Int(b[i + k]) }
                i += n
                if len <= 0 || i + len > total { break }
                out.append(contentsOf: [0, 0, 0, 1])
                out.append(b.baseAddress!.advanced(by: i).assumingMemoryBound(to: UInt8.self), count: len)
                i += len
            }
        }
        let t = CMSampleBufferGetPresentationTimeStamp(sb)
        let sec = CMTimeGetSeconds(t)
        let ptsUs = sec.isFinite ? Int64((sec * 1_000_000).rounded()) : 0
        onOutput?(key, ptsUs, out, csd)
    }
}
