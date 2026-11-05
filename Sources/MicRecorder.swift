import AVFoundation

/// Records the microphone (you). When the input device changes mid-meeting
/// (e.g. AirPods connect) it starts a new segment file named with its offset
/// from the meeting start, so the transcript timeline stays correct.
final class MicRecorder {
    private var engine = AVAudioEngine()
    private var file: AVAudioFile?
    private var directory: URL?
    private var meetingStart = Date()
    private var configObserver: NSObjectProtocol?

    static func requestPermission() async -> Bool {
        await AVCaptureDevice.requestAccess(for: .audio)
    }

    func start(in directory: URL, meetingStart: Date) throws {
        self.directory = directory
        self.meetingStart = meetingStart
        try startSegment()
    }

    func stop() {
        if let configObserver { NotificationCenter.default.removeObserver(configObserver) }
        configObserver = nil
        engine.inputNode.removeTap(onBus: 0)
        engine.stop()
        file = nil
    }

    private func startSegment() throws {
        guard let directory else { return }
        let input = engine.inputNode
        let format = input.outputFormat(forBus: 0)
        guard format.sampleRate > 0 else { throw RecorderError("No microphone available") }

        let offsetMs = max(0, Int(Date().timeIntervalSince(meetingStart) * 1000))
        let url = directory.appendingPathComponent("me.\(offsetMs).caf")
        let file = try AVAudioFile(forWriting: url, settings: format.settings,
                                   commonFormat: format.commonFormat, interleaved: format.isInterleaved)
        self.file = file
        input.installTap(onBus: 0, bufferSize: 4096, format: format) { buffer, _ in
            try? file.write(from: buffer)
        }
        try engine.start()

        configObserver = NotificationCenter.default.addObserver(
            forName: .AVAudioEngineConfigurationChange, object: engine, queue: .main
        ) { [weak self] _ in self?.restart() }
    }

    private func restart() {
        stop()
        engine = AVAudioEngine()
        do { try startSegment() } catch { NSLog("Minutes: mic restart failed: \(error)") }
    }
}
