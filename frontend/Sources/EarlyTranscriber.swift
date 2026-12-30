import Combine
import Foundation

/// Transcribes the finished 5-minute files of a meeting while it is still being recorded, with
/// `minutes transcribe-ahead`, so that little is left when the user asks for the transcript.
///
/// The call comes first: one file at a time, only while the Mac has room for it, and at the
/// first sign of trouble it stops for the rest of the meeting. Whatever it does not do,
/// `minutes transcribe` does afterwards, so giving up costs time and nothing else.
@MainActor
final class EarlyTranscriber {
    /// How often to look for a finished file, or for the Mac to have room again.
    private static let checkEvery: Duration = .seconds(10)
    /// A 5-minute file takes about a minute. One that takes twice that is competing with
    /// something, most likely the call.
    private static let timeLimit: TimeInterval = 120

    private let health: SystemHealth
    private var recording: Recording?
    private var loop: Task<Void, Never>?
    private var process: Process?
    /// Why the last running file was stopped, when that is a reason not to start another.
    private var trouble: String?
    private var preference: AnyCancellable?

    private struct Recording {
        let folder: URL
        let since: Date
        let language: () -> String
        let isBusy: () -> Bool
        /// Files there were when the backend last had nothing to do: only a new one can change
        /// that. The first of each channel is the one being written.
        var filesSeen = 2
        /// As long a rest as the last file took to transcribe, or a backlog would heat the Mac.
        var restUntil = Date.distantPast
        var waitingFor: String?
        var gaveUp = false
    }

    init(health: SystemHealth) {
        self.health = health
        preference = Preferences.shared.$transcribeEarly.dropFirst().sink { [weak self] isOn in
            if !isOn { self?.kill("turned off in Settings") }
        }
    }

    /// `isBusy` says whether a transcription asked for by the user is still running.
    func start(folder: URL, since: Date, language: @escaping () -> String, isBusy: @escaping () -> Bool) {
        stop()
        health.start()
        recording = Recording(folder: folder, since: since, language: language, isBusy: isBusy)
        loop = Task { [weak self] in
            while !Task.isCancelled {
                await self?.next()
                try? await Task.sleep(for: Self.checkEvery)
            }
        }
    }

    /// Called before Stop renames the folder. The file being transcribed is left for later.
    func stop() {
        loop?.cancel()
        loop = nil
        kill("the recording ended")
        recording = nil
    }

    private func next() async {
        guard Preferences.shared.transcribeEarly, let now = recording, !now.gaveUp,
              now.restUntil < Date(), !now.isBusy() else { return }
        let files = Self.audioFiles(in: now.folder)
        guard files > now.filesSeen else { return }
        health.refresh()
        if let reason = reasonToWait {
            if now.waitingFor != reason { log("waiting: \(reason)") }
            recording?.waitingFor = reason
            return
        }
        recording?.waitingFor = nil

        let started = Date()
        let end = await run(in: now.folder, language: now.language())
        // Stop, and maybe another recording, came while it ran.
        guard recording?.folder == now.folder else { return }
        let seconds = Date().timeIntervalSince(started)
        recording?.restUntil = Date().addingTimeInterval(seconds)
        switch end {
        case .nothingReady: recording?.filesSeen = files
        case .done, .killed: break
        case .failed(let reason):
            recording?.gaveUp = true
            log("no more in this meeting: \(reason)")
        }
    }

    private var reasonToWait: String? {
        if ProcessInfo.processInfo.isLowPowerModeEnabled { return "Low Power Mode is on" }
        if health.memoryPressure != .normal { return "memory pressure" }
        // From "fair" on, macOS asks apps to put off work like this.
        if health.thermalState != .nominal { return "the Mac is warm" }
        return nil
    }

    private enum End {
        case done, nothingReady, killed, failed(String)
    }

    private func run(in folder: URL, language: String) async -> End {
        let process: Process
        let output = Pipe()
        let ended: AsyncStream<Int32>
        do {
            process = try Backend.process(["transcribe-ahead", folder.path, language])
            process.standardOutput = output
            process.standardError = output
            ended = AsyncStream { continuation in
                process.terminationHandler = {
                    continuation.yield($0.terminationStatus)
                    continuation.finish()
                }
            }
            try process.run()
        } catch {
            return .failed(error.localizedDescription)
        }
        // Or the read below would never end.
        try? output.fileHandleForWriting.close()
        self.process = process
        trouble = nil
        log("started")
        let started = Date()
        let watch = Task {
            while !Task.isCancelled {
                try? await Task.sleep(for: .seconds(1))
                guard !Task.isCancelled, self.process === process else { return }
                if let reason = reasonToStop(since: started) {
                    trouble = reason
                    kill(reason)
                }
            }
        }
        defer { watch.cancel() }

        // Not `bytes`, which can wait for another command's output (`SearchUpdater`), and a
        // file that had ended would then look like one that takes too long.
        let text = await withCheckedContinuation { continuation in
            DispatchQueue.global(qos: .utility).async {
                let data = output.fileHandleForReading.readDataToEndOfFile()
                continuation.resume(returning: String(decoding: data, as: UTF8.self))
            }
        }
        let lines = text.split(separator: "\n").map(String.init).filter { !$0.hasPrefix("STATUS ") }
        var status: Int32 = 0
        for await code in ended { status = code }
        // `kill` cleared it, and said why.
        guard self.process === process else { return trouble.map(End.failed) ?? .killed }
        self.process = nil
        let seconds = Int(Date().timeIntervalSince(started))
        log((["ended after \(seconds) s"] + lines).joined(separator: "\n"))
        if status != 0 { return .failed(lines.last ?? "no output") }
        return lines.contains("AHEAD none") ? .nothingReady : .done
    }

    /// What makes a running file not worth it. A memory warning is not here: the file itself
    /// can cause one on a Mac that was close to it.
    private func reasonToStop(since started: Date) -> String? {
        if health.memoryPressure == .critical { return "memory pressure is critical" }
        if health.isThermallyThrottled { return "the Mac is throttling" }
        if Date().timeIntervalSince(started) > Self.timeLimit { return "a file took too long" }
        return nil
    }

    private func kill(_ reason: String) {
        guard let process else { return }
        self.process = nil
        log("stopped: \(reason)")
        Backend.stop(process)
    }

    /// In process.log, with the clock and the recording's time: what a stutter in the call
    /// can be compared with.
    private func log(_ text: String) {
        guard let recording else { return }
        let elapsed = formatElapsed(Date().timeIntervalSince(recording.since))
        let clock = Date().formatted(date: .omitted, time: .standard)
        MeetingStore.appendLog("== transcribe-ahead \(clock) [\(elapsed)] \(text)\n", to: recording.folder)
    }

    private static func audioFiles(in folder: URL) -> Int {
        let audio = folder.appendingPathComponent("audio").path
        let names = (try? FileManager.default.contentsOfDirectory(atPath: audio)) ?? []
        return names.filter { $0.hasSuffix(".wav") && !$0.hasPrefix(".") }.count
    }
}
