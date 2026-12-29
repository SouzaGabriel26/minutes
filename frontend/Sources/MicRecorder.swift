import AVFoundation

/// Records the microphone (you). When the input device changes mid-meeting
/// (e.g. AirPods connect) it starts a new segment file named with its offset
/// from the meeting start, so the transcript timeline stays correct.
final class MicRecorder {
    let stats = ChannelStats()
    private var engine = AVAudioEngine()
    private var writer: CompactAudioWriter?
    private var directory: URL?
    private var meetingStart = Date()
    private var configObserver: NSObjectProtocol?

    static func requestPermission() async -> Bool {
        await AVCaptureDevice.requestAccess(for: .audio)
    }

    func start(in directory: URL, meetingStart: Date) throws {
        self.directory = directory
        self.meetingStart = meetingStart
        stats.reset()
        try startSegment()
    }

    func stop() {
        // As in SystemAudioRecorder: clearing the folder turns a device-change restart that
        // still arrives after Stop into a no-op. Without it, the microphone could come back on.
        directory = nil
        teardown()
    }

    private func teardown() {
        if let configObserver { NotificationCenter.default.removeObserver(configObserver) }
        configObserver = nil
        engine.inputNode.removeTap(onBus: 0)
        engine.stop()
        writer = nil
    }

    private func startSegment() throws {
        guard let directory else { return }
        let input = engine.inputNode
        let format = input.outputFormat(forBus: 0)
        guard format.sampleRate > 0 else { throw RecorderError("No microphone available") }

        let offsetMs = max(0, Int(Date().timeIntervalSince(meetingStart) * 1000))
        let writer = try CompactAudioWriter(directory: directory, speaker: "me", offsetMs: offsetMs,
                                            sourceFormat: format, stats: stats)
        self.writer = writer
        input.installTap(onBus: 0, bufferSize: 4096, format: format) { buffer, _ in
            writer.write(buffer)
        }
        try engine.start()
        CaptureLog.write(directory, "mic segment at \(offsetMs) ms: \(format)")

        configObserver = NotificationCenter.default.addObserver(
            forName: .AVAudioEngineConfigurationChange, object: engine, queue: .main
        ) { [weak self] _ in self?.restart() }
    }

    private func restart() {
        guard let directory else { return }
        teardown()
        engine = AVAudioEngine()
        do {
            try startSegment()
        } catch {
            CaptureLog.write(directory, "mic restart failed: \(error)")
        }
    }
}

/// Appends capture diagnostics to <meeting>/audio/capture.log.
enum CaptureLog {
    /// Both recorders cut files at about the same moment, from different threads.
    private static let lock = NSLock()

    static func write(_ audioDirectory: URL, _ message: String) {
        lock.lock()
        defer { lock.unlock() }
        let line = "\(Date().ISO8601Format()) \(message)\n"
        let url = audioDirectory.appendingPathComponent("capture.log")
        if let handle = try? FileHandle(forWritingTo: url) {
            handle.seekToEndOfFile()
            handle.write(Data(line.utf8))
            try? handle.close()
        } else {
            try? line.write(to: url, atomically: true, encoding: .utf8)
        }
    }
}
