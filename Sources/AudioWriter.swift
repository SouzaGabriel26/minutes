import AVFoundation

/// Live stats for one channel, written from audio threads and read by the UI.
final class ChannelStats: @unchecked Sendable {
    struct Snapshot {
        var level: Float = 0
        var lastSoundAt: Date?
        var secondsWritten: Double = 0
        var segmentStartedAt = Date()
        var sourceSampleRate: Double = 0
    }

    /// About -46 dBFS: quieter than this counts as silence.
    private static let soundThreshold: Float = 0.005
    private let lock = NSLock()
    private var state = Snapshot()

    var snapshot: Snapshot { lock.withLock { state } }

    func beginSegment(sourceSampleRate: Double) {
        lock.withLock {
            state.secondsWritten = 0
            state.segmentStartedAt = Date()
            state.sourceSampleRate = sourceSampleRate
        }
    }

    func reset() {
        lock.withLock { state = Snapshot() }
    }

    fileprivate func record(_ buffer: AVAudioPCMBuffer) {
        guard let samples = buffer.floatChannelData?[0], buffer.frameLength > 0 else { return }
        var sum: Float = 0
        for i in 0..<Int(buffer.frameLength) { sum += samples[i] * samples[i] }
        let rms = (sum / Float(buffer.frameLength)).squareRoot()
        let seconds = Double(buffer.frameLength) / buffer.format.sampleRate
        lock.withLock {
            state.level = rms
            state.secondsWritten += seconds
            if rms > Self.soundThreshold { state.lastSoundAt = Date() }
        }
    }
}

/// Converts whatever the device delivers into 16 kHz mono 16-bit WAV, the
/// format Whisper wants (~115 MB/hour instead of ~1 GB/hour of raw float audio).
final class CompactAudioWriter {
    static let outputFormat = AVAudioFormat(commonFormat: .pcmFormatFloat32, sampleRate: 16_000,
                                            channels: 1, interleaved: false)!
    private let file: AVAudioFile
    private let converter: AVAudioConverter
    private let stats: ChannelStats

    init(url: URL, sourceFormat: AVAudioFormat, stats: ChannelStats) throws {
        let settings: [String: Any] = [
            AVFormatIDKey: kAudioFormatLinearPCM,
            AVSampleRateKey: 16_000,
            AVNumberOfChannelsKey: 1,
            AVLinearPCMBitDepthKey: 16,
            AVLinearPCMIsFloatKey: false,
            AVLinearPCMIsBigEndianKey: false,
        ]
        file = try AVAudioFile(forWriting: url, settings: settings,
                               commonFormat: .pcmFormatFloat32, interleaved: false)
        guard let converter = AVAudioConverter(from: sourceFormat, to: Self.outputFormat) else {
            throw RecorderError("Can't convert from \(sourceFormat)")
        }
        converter.downmix = true
        self.converter = converter
        self.stats = stats
        stats.beginSegment(sourceSampleRate: sourceFormat.sampleRate)
    }

    func write(_ buffer: AVAudioPCMBuffer) {
        let ratio = Self.outputFormat.sampleRate / buffer.format.sampleRate
        let capacity = AVAudioFrameCount(Double(buffer.frameLength) * ratio) + 64
        guard let output = AVAudioPCMBuffer(pcmFormat: Self.outputFormat, frameCapacity: capacity) else { return }

        var supplied = false
        var error: NSError?
        converter.convert(to: output, error: &error) { _, status in
            if supplied {
                status.pointee = .noDataNow
                return nil
            }
            supplied = true
            status.pointee = .haveData
            return buffer
        }
        guard error == nil, output.frameLength > 0 else { return }
        stats.record(output)
        try? file.write(from: output)
    }
}
