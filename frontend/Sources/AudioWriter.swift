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

    /// Returns the buffer's RMS level.
    @discardableResult
    fileprivate func record(_ buffer: AVAudioPCMBuffer) -> Float {
        guard let samples = buffer.floatChannelData?[0], buffer.frameLength > 0 else { return 0 }
        var sum: Float = 0
        for i in 0..<Int(buffer.frameLength) { sum += samples[i] * samples[i] }
        let rms = (sum / Float(buffer.frameLength)).squareRoot()
        let seconds = Double(buffer.frameLength) / buffer.format.sampleRate
        lock.withLock {
            state.level = rms
            state.secondsWritten += seconds
            if rms > Self.soundThreshold { state.lastSoundAt = Date() }
        }
        return rms
    }
}

/// Converts whatever the device delivers into 16 kHz mono 16-bit WAV, the
/// format Whisper wants (~115 MB/hour instead of ~1 GB/hour of raw float audio).
///
/// The recording is split into files of about `chunkSeconds`, named
/// <speaker>.<offset-ms>.wav like a device-change segment. A crash then loses at
/// most the open file, and the pipeline only ever holds one file in memory.
/// Switching files keeps the converter, so no sample is lost or doubled.
final class CompactAudioWriter {
    static let outputFormat = AVAudioFormat(commonFormat: .pcmFormatFloat32, sampleRate: 16_000,
                                            channels: 1, interleaved: false)!
    /// About 5 minutes per file. Override for testing with
    /// `defaults write dev.gabrielsouza.minutes chunkSeconds 30` (minimum 30:
    /// echo removal needs 20 s of audio in a file to measure the speaker→mic delay).
    static var chunkSeconds: Double {
        let override = UserDefaults.standard.double(forKey: "chunkSeconds")
        return override > 0 ? max(30, override) : 300
    }
    /// Past chunkSeconds, wait for a pause so the cut doesn't split a word,
    /// but cut anyway after this long without one.
    private static let maxPauseWaitSeconds: Double = 30
    /// About -40 dBFS: a buffer this quiet is a pause between words.
    private static let pauseLevel: Float = 0.01
    /// A pause must last this long. System audio arrives in ~10 ms buffers, so a
    /// single quiet one can be the closure of a consonant inside a word.
    private static let pauseSeconds: Double = 0.2
    private static let fileSettings: [String: Any] = [
        AVFormatIDKey: kAudioFormatLinearPCM,
        AVSampleRateKey: 16_000,
        AVNumberOfChannelsKey: 1,
        AVLinearPCMBitDepthKey: 16,
        AVLinearPCMIsFloatKey: false,
        AVLinearPCMIsBigEndianKey: false,
    ]

    let firstURL: URL
    private var file: AVAudioFile
    private let converter: AVAudioConverter
    private let stats: ChannelStats
    private let directory: URL
    private let speaker: String
    private let startOffsetMs: Int
    private let chunkFrames: AVAudioFramePosition
    private let maxChunkFrames: AVAudioFramePosition
    /// 16 kHz frames written since startOffsetMs, across all files.
    private var totalFrames: AVAudioFramePosition = 0
    private var fileStartFrame: AVAudioFramePosition = 0
    /// Consecutive quiet 16 kHz frames up to the last buffer written.
    private var quietFrames: AVAudioFramePosition = 0

    init(directory: URL, speaker: String, offsetMs: Int, sourceFormat: AVAudioFormat, stats: ChannelStats) throws {
        self.directory = directory
        self.speaker = speaker
        startOffsetMs = offsetMs
        firstURL = directory.appendingPathComponent("\(speaker).\(offsetMs).wav")
        file = try AVAudioFile(forWriting: firstURL, settings: Self.fileSettings,
                               commonFormat: .pcmFormatFloat32, interleaved: false)
        guard let converter = AVAudioConverter(from: sourceFormat, to: Self.outputFormat) else {
            throw RecorderError("Can't convert from \(sourceFormat)")
        }
        converter.downmix = true
        self.converter = converter
        self.stats = stats
        let rate = Self.outputFormat.sampleRate
        chunkFrames = AVAudioFramePosition(Self.chunkSeconds * rate)
        maxChunkFrames = chunkFrames + AVAudioFramePosition(Self.maxPauseWaitSeconds * rate)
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
        let level = stats.record(output)
        try? file.write(from: output)
        totalFrames += AVAudioFramePosition(output.frameLength)

        let fileFrames = totalFrames - fileStartFrame
        quietFrames = level < Self.pauseLevel ? quietFrames + AVAudioFramePosition(output.frameLength) : 0
        let inPause = quietFrames >= AVAudioFramePosition(Self.pauseSeconds * Self.outputFormat.sampleRate)
        if fileFrames >= maxChunkFrames || (fileFrames >= chunkFrames && inPause) {
            startNextFile()
        }
    }

    /// The next file starts exactly where this one ended, so its offset comes
    /// from the frame count, not the clock.
    private func startNextFile() {
        let offsetMs = startOffsetMs + Int(totalFrames * 1000 / AVAudioFramePosition(Self.outputFormat.sampleRate))
        let url = directory.appendingPathComponent("\(speaker).\(offsetMs).wav")
        do {
            // Replacing the file releases the old one, which finalizes its header.
            file = try AVAudioFile(forWriting: url, settings: Self.fileSettings,
                                   commonFormat: .pcmFormatFloat32, interleaved: false)
            fileStartFrame = totalFrames
            CaptureLog.write(directory, "\(speaker) chunk at \(offsetMs) ms")
        } catch {
            // Keep writing to the current file and try again a chunk later, not
            // on every buffer (a full disk would otherwise flood the log).
            fileStartFrame = totalFrames
            CaptureLog.write(directory, "\(speaker) chunk at \(offsetMs) ms failed: \(error)")
        }
    }
}
