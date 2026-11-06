import AppKit
import Foundation

struct Meeting: Identifiable, Hashable {
    let folder: URL
    let title: String
    let startedAt: Date?
    let language: String
    let hasTranscript: Bool
    let hasSummary: Bool
    let hasAudio: Bool
    var id: String { folder.path }

    func text(_ file: String) -> String? {
        try? String(contentsOf: folder.appendingPathComponent(file), encoding: .utf8)
    }
}

/// Settings that persist across launches.
@MainActor
final class Preferences: ObservableObject {
    static let shared = Preferences()

    /// Audio is only needed to transcribe; by default it's deleted afterwards.
    @Published var keepAudio = UserDefaults.standard.bool(forKey: "keepAudio") {
        didSet { UserDefaults.standard.set(keepAudio, forKey: "keepAudio") }
    }
    /// Keep the window above other apps.
    @Published var pinned = UserDefaults.standard.bool(forKey: "pinned") {
        didSet { UserDefaults.standard.set(pinned, forKey: "pinned") }
    }
}

/// The meetings saved on disk and the transcribe / summarize jobs running on them.
@MainActor
final class MeetingStore: ObservableObject {
    @Published private(set) var meetings: [Meeting] = []
    /// Folder path → current step, for meetings with a running job.
    @Published private(set) var jobs: [String: String] = [:]
    /// Folder path → error message from the last failed job.
    @Published private(set) var failures: [String: String] = [:]

    /// build.sh stores <repo>/recordings in Info.plist; fall back to ~/Documents/Minutes.
    static let rootFolder: URL = {
        if let path = Bundle.main.object(forInfoDictionaryKey: "MinutesRecordingsFolder") as? String {
            return URL(fileURLWithPath: path, isDirectory: true)
        }
        return FileManager.default.homeDirectoryForCurrentUser
            .appendingPathComponent("Documents/Minutes", isDirectory: true)
    }()

    init() {
        refresh()
    }

    func refresh() {
        let fm = FileManager.default
        let folders = (try? fm.contentsOfDirectory(at: Self.rootFolder, includingPropertiesForKeys: [.isDirectoryKey],
                                                   options: [.skipsHiddenFiles])) ?? []
        meetings = folders.compactMap { folder in
            let metaURL = folder.appendingPathComponent("meta.json")
            guard let data = try? Data(contentsOf: metaURL),
                  let meta = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else { return nil }
            return Meeting(
                folder: folder,
                title: meta["title"] as? String ?? folder.lastPathComponent,
                startedAt: (meta["startedAt"] as? String).flatMap { try? Date($0, strategy: .iso8601) },
                language: meta["language"] as? String ?? "auto",
                hasTranscript: fm.fileExists(atPath: folder.appendingPathComponent("transcript.md").path),
                hasSummary: fm.fileExists(atPath: folder.appendingPathComponent("summary.md").path),
                hasAudio: ((try? fm.contentsOfDirectory(atPath: folder.appendingPathComponent("audio").path)) ?? [])
                    .contains { $0.hasSuffix(".wav") || $0.hasSuffix(".caf") })
        }
        .sorted { ($0.startedAt ?? .distantPast) > ($1.startedAt ?? .distantPast) }
    }

    /// Queues a transcription. Only one runs at a time (Whisper saturates the
    /// GPU, so a second one would only compete for it), and none starts while a
    /// meeting is recording, to keep the call smooth. One already running when
    /// recording starts keeps going; Cancel stops it.
    func transcribe(_ meeting: Meeting, thenSummarize: Bool = false) {
        let key = meeting.id
        guard jobs[key] == nil, recordingFolder != key else { return }
        failures[key] = nil
        queue.append(QueuedTranscription(folder: meeting.folder, language: meeting.language,
                                         thenSummarize: thenSummarize))
        jobs[key] = waitingLabel
        startNextTranscription()
    }

    /// Summaries run in Claude, not on this Mac, so they skip the queue.
    func summarize(_ meeting: Meeting) {
        run("summarize", on: meeting.folder, arguments: [])
    }

    /// The folder of the meeting being recorded. Set by MeetingSession; queued
    /// transcriptions wait until it's nil again.
    @Published var recordingFolder: String? {
        didSet {
            for item in queue { jobs[item.folder.path] = waitingLabel }
            startNextTranscription()
        }
    }

    /// Removes the recordings but keeps the transcript, notes and summary.
    func deleteAudio(_ meeting: Meeting) {
        let audio = meeting.folder.appendingPathComponent("audio")
        let files = (try? FileManager.default.contentsOfDirectory(at: audio, includingPropertiesForKeys: nil)) ?? []
        for file in files where ["wav", "caf"].contains(file.pathExtension) || file.lastPathComponent == "original" {
            try? FileManager.default.removeItem(at: file)
        }
        refresh()
    }

    /// Moves the whole meeting folder to the Trash.
    func delete(_ meeting: Meeting) {
        try? FileManager.default.trashItem(at: meeting.folder, resultingItemURL: nil)
        refresh()
    }

    func openFolder(_ meeting: Meeting) {
        NSWorkspace.shared.open(meeting.folder)
    }

    func openInVSCode(_ meeting: Meeting) {
        guard let vscode = NSWorkspace.shared.urlForApplication(withBundleIdentifier: "com.microsoft.VSCode") else {
            openFolder(meeting)
            return
        }
        NSWorkspace.shared.open([meeting.folder], withApplicationAt: vscode, configuration: NSWorkspace.OpenConfiguration())
    }

    // MARK: - Jobs

    private struct QueuedTranscription {
        let folder: URL
        let language: String
        let thenSummarize: Bool
    }

    private var queue: [QueuedTranscription] = []
    private var transcribing: String?

    private var waitingLabel: String {
        recordingFolder == nil ? "Waiting…" : "Waiting for recording to end"
    }

    private func startNextTranscription() {
        guard transcribing == nil, recordingFolder == nil, !queue.isEmpty else { return }
        let next = queue.removeFirst()
        let key = next.folder.path
        jobs[key] = nil
        transcribing = key
        run("transcribe", on: next.folder, arguments: [next.language]) { [weak self] succeeded in
            guard let self else { return }
            self.transcribing = nil
            if succeeded && next.thenSummarize {
                self.run("summarize", on: next.folder, arguments: [])
            }
            self.startNextTranscription()
        }
    }

    private func run(_ script: String, on folder: URL, arguments: [String],
                     completion: ((Bool) -> Void)? = nil) {
        let key = folder.path
        guard jobs[key] == nil else { return }
        guard let scriptURL = Bundle.main.url(forResource: script, withExtension: "sh") else {
            failures[key] = "\(script).sh is missing from the app bundle"
            completion?(false)
            return
        }
        failures[key] = nil
        jobs[key] = "Starting…"

        let task = Process()
        task.executableURL = URL(fileURLWithPath: "/bin/bash")
        task.arguments = [scriptURL.path, folder.path] + arguments
        var environment = ProcessInfo.processInfo.environment
        environment["MINUTES_KEEP_AUDIO"] = Preferences.shared.keepAudio ? "1" : "0"
        task.environment = environment
        let pipe = Pipe()
        task.standardOutput = pipe
        task.standardError = pipe

        var log = "== \(script) \(Date().ISO8601Format())\n"
        pipe.fileHandleForReading.readabilityHandler = { handle in
            guard let chunk = String(data: handle.availableData, encoding: .utf8), !chunk.isEmpty else { return }
            Task { @MainActor in
                log += chunk
                for line in chunk.split(separator: "\n") where line.hasPrefix("STATUS ") {
                    self.jobs[key] = String(line.dropFirst(7))
                }
            }
        }
        task.terminationHandler = { task in
            pipe.fileHandleForReading.readabilityHandler = nil
            Task { @MainActor in
                let succeeded = task.terminationStatus == 0
                Self.appendLog(log, to: folder)
                self.jobs[key] = nil
                if !succeeded {
                    let lastLine = log.split(separator: "\n").last.map(String.init) ?? "unknown error"
                    self.failures[key] = "\(script.capitalized) failed: \(lastLine)"
                }
                self.refresh()
                completion?(succeeded)
            }
        }
        do {
            try task.run()
        } catch {
            jobs[key] = nil
            failures[key] = error.localizedDescription
            completion?(false)
        }
    }

    private static func appendLog(_ text: String, to folder: URL) {
        let url = folder.appendingPathComponent("process.log")
        if let handle = try? FileHandle(forWritingTo: url) {
            handle.seekToEndOfFile()
            handle.write(Data(text.utf8))
            try? handle.close()
        } else {
            try? text.write(to: url, atomically: true, encoding: .utf8)
        }
    }
}
