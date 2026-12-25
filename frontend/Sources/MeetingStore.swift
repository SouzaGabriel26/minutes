import AppKit
import Foundation

struct Meeting: Identifiable, Hashable {
    let folder: URL
    let title: String
    let startedAt: Date?
    let endedAt: Date?
    let language: String
    let hasTranscript: Bool
    let hasSummary: Bool
    let hasAudio: Bool
    /// meta.json's `attendees`: the person recording first, then everyone else.
    let attendees: [String]
    var id: String { folder.path }

    /// Everyone but the person recording.
    var others: [String] { Array(attendees.dropFirst()) }

    var duration: TimeInterval? {
        guard let startedAt, let endedAt else { return nil }
        return endedAt.timeIntervalSince(startedAt)
    }

    func text(_ file: String) -> String? {
        try? String(contentsOf: folder.appendingPathComponent(file), encoding: .utf8)
    }

    /// speakers.json: the names laid over transcript labels (docs/contracts.md).
    /// Read once per refresh, not on every view update.
    let speakerNames: [SpeakerName]

    static func readSpeakerNames(in folder: URL) -> [SpeakerName] {
        guard let data = try? Data(contentsOf: folder.appendingPathComponent("speakers.json")),
              let file = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
              let list = file["speakers"] as? [[String: Any]] else { return [] }
        return list.compactMap { SpeakerName($0) }
    }
}

/// One entry of speakers.json. `shown` names replace the label in the app; the
/// others are only suggestions for the user to confirm.
struct SpeakerName: Hashable {
    let label: String
    let name: String
    let source: String  // "attendee", "inferred" or "user"
    let score: Double
    let shown: Bool

    init(label: String, name: String, source: String, score: Double, shown: Bool) {
        self.label = label
        self.name = name
        self.source = source
        self.score = score
        self.shown = shown
    }

    init?(_ json: [String: Any]) {
        guard let label = json["label"] as? String, let name = json["name"] as? String,
              let source = json["source"] as? String else { return nil }
        self.init(label: label, name: name, source: source,
                  score: (json["score"] as? NSNumber)?.doubleValue ?? 0,
                  shown: json["shown"] as? Bool ?? false)
    }

    var json: [String: Any] {
        ["label": label, "name": name, "source": source, "score": score, "shown": shown]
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
    /// How the person recording is listed first in each meeting's attendees.
    @Published var yourName = UserDefaults.standard.string(forKey: "yourName") ?? "" {
        didSet { UserDefaults.standard.set(yourName, forKey: "yourName") }
    }
    /// Keep the window above other apps.
    @Published var pinned = UserDefaults.standard.bool(forKey: "pinned") {
        didSet { UserDefaults.standard.set(pinned, forKey: "pinned") }
    }
    /// For sharing the screen: no menu bar icon, no Dock badge, the window hides
    /// when recording starts, and Start/Stop move to the Dock icon's menu.
    @Published var discreet = UserDefaults.standard.bool(forKey: "discreet") {
        didSet { UserDefaults.standard.set(discreet, forKey: "discreet") }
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

    /// frontend/build.sh stores <repo>/recordings in Info.plist; fall back to ~/Documents/Minutes.
    static let rootFolder: URL = {
        if let path = Bundle.main.object(forInfoDictionaryKey: "MinutesRecordingsFolder") as? String {
            return URL(fileURLWithPath: path, isDirectory: true)
        }
        return FileManager.default.homeDirectoryForCurrentUser
            .appendingPathComponent("Documents/Minutes", isDirectory: true)
    }()

    /// frontend/build.sh stores the pinned copy of backend/ it built for this app in
    /// Info.plist; the jobs run its `minutes` command. Read once, at launch.
    static let pipelineFolder: URL? = (Bundle.main.object(forInfoDictionaryKey: "MinutesPipelineFolder") as? String)
        .map { URL(fileURLWithPath: $0, isDirectory: true) }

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
                endedAt: (meta["endedAt"] as? String).flatMap { try? Date($0, strategy: .iso8601) },
                language: meta["language"] as? String ?? "auto",
                hasTranscript: fm.fileExists(atPath: folder.appendingPathComponent("transcript.md").path),
                hasSummary: fm.fileExists(atPath: folder.appendingPathComponent("summary.md").path),
                hasAudio: ((try? fm.contentsOfDirectory(atPath: folder.appendingPathComponent("audio").path)) ?? [])
                    .contains { $0.hasSuffix(".wav") || $0.hasSuffix(".caf") },
                attendees: meta["attendees"] as? [String] ?? [],
                speakerNames: Meeting.readSpeakerNames(in: folder))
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

    /// Summaries run in Claude, so they skip the queue. Their last step, the search
    /// index, does run on this Mac, but for
    /// seconds, except the first time, when it goes through every older meeting.
    func summarize(_ meeting: Meeting) {
        run("summarize", on: meeting.folder, arguments: [])
    }

    /// The last part of `summarize` by itself, for when only that part failed: the
    /// meeting's type and the search index.
    func enrich(_ meeting: Meeting) {
        run("enrich", on: meeting.folder, arguments: [])
    }

    /// Removes a queued job, or stops a running one with everything it started.
    func cancel(_ meeting: Meeting) {
        let key = meeting.id
        if let index = queue.firstIndex(where: { $0.folder.path == key }) {
            queue.remove(at: index)
            jobs[key] = nil
        } else if let process = processes[key], process.isRunning {
            // A job that already exited (its termination handler is pending)
            // finished on its own and must not count as cancelled.
            cancelled.insert(key)
            jobs[key] = "Cancelling…"
            // Jobs run in their own process group (see run), so this also stops
            // whisper-cli, speech or claude, whatever the job started.
            let pid = process.processIdentifier
            if kill(-pid, SIGTERM) != 0 {
                // The launcher hasn't created the group yet: stop it before it
                // starts the job, and the group in case it just did.
                process.terminate()
                kill(-pid, SIGTERM)
            }
        } else if processes[key] == nil {
            // Neither queued nor running: a stale label. Clear it rather than
            // leave a Cancel button that does nothing.
            jobs[key] = nil
        }
    }

    /// Called as the app quits: queued jobs are dropped, so stopping the
    /// recording doesn't start one that would be orphaned when the app exits.
    func prepareToQuit() {
        quitting = true
        queue.removeAll()
    }

    func isQueued(_ meeting: Meeting) -> Bool {
        queue.contains { $0.folder.path == meeting.id }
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
        for file in files where ["wav", "caf", "broken"].contains(file.pathExtension) || file.lastPathComponent == "original" {
            try? FileManager.default.removeItem(at: file)
        }
        // Voice separation's per-file cache holds voice embeddings (voiceprints); only
        // speakers/turns.json, who spoke when, is kept with the transcript.
        let speakers = audio.appendingPathComponent("speakers")
        let cached = (try? FileManager.default.contentsOfDirectory(at: speakers, includingPropertiesForKeys: nil)) ?? []
        for file in cached where file.lastPathComponent.hasPrefix("them.") {
            try? FileManager.default.removeItem(at: file)
        }
        refresh()
    }

    /// Writes who took part into meta.json, the person recording first, keeping
    /// every other key. An empty list removes the key.
    func setAttendees(_ meeting: Meeting, others: [String]) {
        let url = meeting.folder.appendingPathComponent("meta.json")
        guard let data = try? Data(contentsOf: url),
              var meta = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else { return }
        let names = others.map { $0.trimmingCharacters(in: .whitespaces) }.filter { !$0.isEmpty }
        if names.isEmpty {
            meta["attendees"] = nil
        } else {
            let you = Preferences.shared.yourName.trimmingCharacters(in: .whitespaces)
            meta["attendees"] = [you.isEmpty ? "Me" : you] + names
        }
        if let out = try? JSONSerialization.data(withJSONObject: meta, options: [.prettyPrinted]) {
            try? out.write(to: url, options: .atomic)  // a torn meta.json would hide the meeting
        }
        refresh()
    }

    /// The user says who a transcript label is. It wins over any inferred name,
    /// and the next summary is told. An empty name forgets the user's choice.
    func nameSpeaker(_ meeting: Meeting, label: String, name: String) {
        let trimmed = name.trimmingCharacters(in: .whitespaces)
        // Read from disk: `meeting` may be from before the last refresh.
        var names = Meeting.readSpeakerNames(in: meeting.folder).compactMap { entry -> SpeakerName? in
            guard entry.label == label else { return entry }
            // Forgetting drops the user's name and hides the others, kept as suggestions.
            if !trimmed.isEmpty || entry.source == "user" { return nil }
            return SpeakerName(label: entry.label, name: entry.name, source: entry.source,
                               score: entry.score, shown: false)
        }
        if !trimmed.isEmpty {
            names.append(SpeakerName(label: label, name: trimmed, source: "user", score: 1, shown: true))
        }
        let file: [String: Any] = ["schema_version": 1, "speakers": names.map(\.json)]
        if let data = try? JSONSerialization.data(withJSONObject: file, options: [.prettyPrinted, .sortedKeys]) {
            try? data.write(to: meeting.folder.appendingPathComponent("speakers.json"), options: .atomic)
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

    /// The absolute path, ready to paste into an agent's prompt as context.
    func copyFolderPath(_ meeting: Meeting) {
        NSPasteboard.general.clearContents()
        NSPasteboard.general.setString(meeting.folder.path, forType: .string)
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
    private var processes: [String: Process] = [:]
    private var cancelled: Set<String> = []
    private var quitting = false

    private var waitingLabel: String {
        recordingFolder == nil ? "Waiting…" : "Waiting for recording to end"
    }

    private func startNextTranscription() {
        guard !quitting, transcribing == nil, recordingFolder == nil, !queue.isEmpty else { return }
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

    /// Python puts the job in its own process group before running the command,
    /// so cancel can stop the whole tree at once. Foundation's Process can't.
    private static let launcher = "import os, sys; os.setpgid(0, 0); os.execv(sys.argv[1], sys.argv[1:])"

    /// Runs `minutes <command> <folder> <arguments>` from the pinned backend copy.
    private func run(_ command: String, on folder: URL, arguments: [String],
                     completion: ((Bool) -> Void)? = nil) {
        let key = folder.path
        guard jobs[key] == nil else { return }
        guard let minutes = Self.pipelineFolder?.appendingPathComponent("backend/.venv/bin/minutes"),
              FileManager.default.isExecutableFile(atPath: minutes.path) else {
            // No key: built before the backend copy existed. A missing file: the copy
            // was removed by a later build while this app kept running.
            failures[key] = "The app's backend is missing: quit and reopen Minutes, or run frontend/build.sh"
            completion?(false)
            return
        }
        failures[key] = nil
        jobs[key] = "Starting…"

        let task = Process()
        task.executableURL = URL(fileURLWithPath: "/usr/bin/python3")
        task.arguments = ["-I", "-c", Self.launcher, minutes.path, command, folder.path] + arguments
        var environment = ProcessInfo.processInfo.environment
        environment["MINUTES_KEEP_AUDIO"] = Preferences.shared.keepAudio ? "1" : "0"
        // STATUS lines must reach the UI as they are printed, not when a pipe buffer fills.
        environment["PYTHONUNBUFFERED"] = "1"
        // The venv's Python runs without -I, so nothing from launchctl may redirect it.
        environment["PYTHONPATH"] = nil
        environment["PYTHONHOME"] = nil
        task.environment = environment
        let pipe = Pipe()
        task.standardOutput = pipe
        task.standardError = pipe

        var log = "== \(command) \(Date().ISO8601Format())\n"
        pipe.fileHandleForReading.readabilityHandler = { handle in
            guard let chunk = String(data: handle.availableData, encoding: .utf8), !chunk.isEmpty else { return }
            Task { @MainActor in
                log += chunk
                // Output can arrive after the termination handler cleared the job;
                // a late "STATUS Done" would otherwise bring back a spinner forever.
                guard self.processes[key] === task, !self.cancelled.contains(key) else { return }
                for line in chunk.split(separator: "\n") where line.hasPrefix("STATUS ") {
                    self.jobs[key] = String(line.dropFirst(7))
                }
            }
        }
        task.terminationHandler = { task in
            pipe.fileHandleForReading.readabilityHandler = nil
            Task { @MainActor in
                let wasCancelled = self.cancelled.remove(key) != nil
                let succeeded = !wasCancelled && task.terminationStatus == 0
                Self.appendLog(log + (wasCancelled ? "== cancelled\n" : ""), to: folder)
                self.jobs[key] = nil
                self.processes[key] = nil
                if !wasCancelled && !succeeded {
                    let lastLine = log.split(separator: "\n").last.map(String.init) ?? "unknown error"
                    self.failures[key] = "\(command.capitalized) failed: \(lastLine)"
                }
                self.refresh()
                completion?(succeeded)
            }
        }
        do {
            try task.run()
            processes[key] = task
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
