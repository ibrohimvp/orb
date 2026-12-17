import AVFoundation
import Foundation

/// Converts microphone buffers from the capture session to 48 kHz PCM16 (interleaved), the format
/// the PC app expects. Timestamps stay on the capture session clock, the same clock as the video.
final class AudioPipe {
    static let rate = 48000.0

    private var converter: AVAudioConverter?
    private var inFormat: AVAudioFormat?
    private var outFormat: AVAudioFormat?

    var onFormat: ((Int, Int) -> Void)?
    var onAudio: ((Int64, Data) -> Void)?

    func reset() {
        converter = nil
        inFormat = nil
        outFormat = nil
    }

    func process(_ sb: CMSampleBuffer) {
        guard let fd = CMSampleBufferGetFormatDescription(sb),
              let asbdPtr = CMAudioFormatDescriptionGetStreamBasicDescription(fd) else { return }
        var asbd = asbdPtr.pointee
        guard let inF = AVAudioFormat(streamDescription: &asbd) else { return }
        if converter == nil || inFormat == nil || !(inFormat! == inF) {
            let ch = AVAudioChannelCount(min(2, max(1, Int(inF.channelCount))))
            guard let outF = AVAudioFormat(commonFormat: .pcmFormatInt16, sampleRate: Self.rate, channels: ch,
                                           interleaved: true),
                  let conv = AVAudioConverter(from: inF, to: outF) else { return }
            converter = conv
            inFormat = inF
            outFormat = outF
            onFormat?(Int(Self.rate), Int(ch))
        }
        guard let conv = converter, let outF = outFormat else { return }
        let frames = CMSampleBufferGetNumSamples(sb)
        guard frames > 0, let inBuf = AVAudioPCMBuffer(pcmFormat: inF, frameCapacity: AVAudioFrameCount(frames)) else { return }
        inBuf.frameLength = AVAudioFrameCount(frames)
        let st = CMSampleBufferCopyPCMDataIntoAudioBufferList(sb, at: 0, frameCount: Int32(frames),
                                                              into: inBuf.mutableAudioBufferList)
        guard st == noErr else { return }
        let cap = AVAudioFrameCount(Double(frames) * Self.rate / max(1, inF.sampleRate)) + 64
        guard let outBuf = AVAudioPCMBuffer(pcmFormat: outF, frameCapacity: cap) else { return }
        var fed = false
        var err: NSError?
        conv.convert(to: outBuf, error: &err) { _, status in
            if fed {
                status.pointee = .noDataNow
                return nil
            }
            fed = true
            status.pointee = .haveData
            return inBuf
        }
        guard err == nil, outBuf.frameLength > 0, let p = outBuf.int16ChannelData else { return }
        let bytes = Int(outBuf.frameLength) * Int(outF.channelCount) * 2
        let data = Data(bytes: p[0], count: bytes)
        let t = CMTimeGetSeconds(CMSampleBufferGetPresentationTimeStamp(sb))
        let pts = t.isFinite ? Int64((t * 1_000_000).rounded()) : 0
        onAudio?(pts, data)
    }
}
