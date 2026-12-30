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

    /// type.json, read like the names. nil when the meeting has no type yet.
    let type: MeetingType?
}

/// What kind of meeting it was ("planning", "1:1"): free text, chosen by the LLM or by
/// the user (docs/contracts.md).
struct MeetingType: Hashable {
    let name: String
    let source: String  // "llm" or "user"

    init(name: String, source: String) {
        self.name = name
        self.source = source
    }

    init?(in folder: URL) {
        guard let data = try? Data(contentsOf: folder.appendingPathComponent("type.json")),
              let file = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
              // As strict as the backend, which would find the type again.
              file["schema_version"] as? Int == 1,
              let name = file["name"] as? String, !Self.tidy(name).isEmpty,
              let source = file["source"] as? String, ["llm", "user"].contains(source) else { return nil }
        self.init(name: name, source: source)
    }

    func save(in folder: URL) {
        let file: [String: Any] = ["schema_version": 1, "name": name, "source": source]
        if let data = try? JSONSerialization.data(withJSONObject: file, options: [.prettyPrinted, .sortedKeys]) {
            try? data.write(to: folder.appendingPathComponent("type.json"), options: .atomic)
        }
    }

    /// One line, with no spaces around it.
    static func tidy(_ name: String) -> String {
        name.split(whereSeparator: \.isWhitespace).joined(separator: " ")
    }

    /// "Kick-off" and "kick off" are one type, as they are for the backend (`text.py`).
    static func isSame(_ a: String, _ b: String) -> Bool {
        words(a) == words(b)
    }

    private static func words(_ name: String) -> [String] {
        let words = name.folding(options: [.caseInsensitive, .diacriticInsensitive], locale: nil)
            .split { !$0.isLetter && !$0.isNumber && $0 != "_" }
            .map(String.init)
        return words.isEmpty ? [name] : words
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

/// Light, dark, or whatever the Mac is in.
enum Appearance: String, CaseIterable, Identifiable {
    case system, light, dark
    var id: String { rawValue }
    var label: String {
        switch self {
        case .system: "Match the Mac"
        case .light: "Light"
        case .dark: "Dark"
        }
    }
    var symbol: String {
        switch self {
        case .system: "circle.lefthalf.filled"
        case .light: "sun.max"
        case .dark: "moon"
        }
    }

    /// For every window of the app, the ones opened later too. Nothing is set when the app
    /// already looks right: setting the same look again leaves the search field's text too
    /// faint to read. So it has to be applied again when the Mac's own look changes.
    @MainActor
    func apply() {
        let isMacDark = UserDefaults.standard.string(forKey: "AppleInterfaceStyle") == "Dark"
        let isDark = self == .dark || (self == .system && isMacDark)
        let wanted: NSAppearance.Name = isDark ? .darkAqua : .aqua
        guard NSApp.effectiveAppearance.bestMatch(from: [.aqua, .darkAqua]) != wanted else { return }
        NSApp.appearance = self == .system ? nil : NSAppearance(named: wanted)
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
    /// Transcribe each finished part of a meeting during the recording. Off by default: it
    /// uses the GPU while the call needs the Mac too.
    @Published var transcribeEarly = UserDefaults.standard.bool(forKey: "transcribeEarly") {
        didSet { UserDefaults.standard.set(transcribeEarly, forKey: "transcribeEarly") }
    }
    /// How the person recording is listed first in each meeting's attendees.
    @Published var yourName = UserDefaults.standard.string(forKey: "yourName") ?? "" {
        didSet { UserDefaults.standard.set(yourName, forKey: "yourName") }
    }
    /// Keep the window above other apps.
    @Published var pinned = UserDefaults.standard.bool(forKey: "pinned") {
        didSet { UserDefaults.standard.set(pinned, forKey: "pinned") }
    }
    @Published var appearance = Appearance(rawValue: UserDefaults.standard.string(forKey: "appearance") ?? "") ?? .system {
        didSet {
            UserDefaults.standard.set(appearance.rawValue, forKey: "appearance")
            appearance.apply()
        }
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
    nonisolated static let rootFolder: URL = {
        if let path = Bundle.main.object(forInfoDictionaryKey: "MinutesRecordingsFolder") as? String {
            return URL(fileURLWithPath: path, isDirectory: true)
        }
        return FileManager.default.homeDirectoryForCurrentUser
            .appendingPathComponent("Documents/Minutes", isDirectory: true)
    }()

    /// Makes the recordings folder if it is missing, and lets only its owner open it: on a Mac
    /// with several accounts, that keeps everything inside it from the others. Best-effort: it
    /// must never stop a recording.
    static func protectRootFolder() {
        let fm = FileManager.default
        try? fm.createDirectory(at: rootFolder, withIntermediateDirectories: true)
        try? fm.setAttributes([.posixPermissions: 0o700], ofItemAtPath: rootFolder.path)
    }

    /// Told of every change that search has to follow.
    let search = SearchUpdater()
    /// A meeting was moved to the Trash.
    var onDeleted: () -> Void = {}

    /// Why this meeting can't be asked about. nil when it can.
    func reasonNotToAsk(_ meeting: Meeting) -> String? {
        if recordingFolder == meeting.id { return "You can ask about this meeting once it is recorded and summarized." }
        if !meeting.hasTranscript {
            return meeting.hasAudio ? "Questions need the transcript and the summary."
                                    : "This meeting has no transcript to answer from."
        }
        if !meeting.hasSummary { return "Questions need the summary. Summarize this meeting first." }
        if search.outdated.contains(meeting.folder.lastPathComponent) {
            return "The transcript changed after the summary. Summarize again to ask about it."
        }
        return nil
    }

    init() {
        Self.protectRootFolder()
        refresh()
        search.onPrepared = { [weak self] in self?.refresh() }
        // What changed outside the app, or just before it quit.
        search.update()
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
                speakerNames: Meeting.readSpeakerNames(in: folder),
                type: MeetingType(in: folder))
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
        run("enrich", named: "Prepare for Questions", on: meeting.folder, arguments: [])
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
            Backend.stop(process)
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
        search.prepareToQuit()
        queue.removeAll()
    }

    /// One can still be running when a recording starts.
    var isTranscribing: Bool { transcribing != nil }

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

    /// Where the last recording was saved: Stop can rename its folder.
    var lastRecorded: String?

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
        search.update()  // the first attendee is the name of “You”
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
        search.update()
    }

    /// The types the meetings have and how many have each, the most used first.
    var types: [(name: String, count: Int)] {
        Dictionary(grouping: meetings.compactMap(\.type?.name)) { $0 }
            .map { (name: $0.key, count: $0.value.count) }
            .sorted { ($1.count, $0.name) < ($0.count, $1.name) }
    }

    /// The user says what kind of meeting it was. It stays when the meeting is summarized
    /// again. A type already in use keeps its spelling.
    func setType(_ meeting: Meeting, name: String) {
        let typed = MeetingType.tidy(name)
        guard !typed.isEmpty else { return }
        let known = types.first { MeetingType.isSame($0.name, typed) }?.name
        MeetingType(name: known ?? typed, source: "user").save(in: meeting.folder)
        refresh()
    }

    /// Gives every meeting of a type another name. The name of another type merges the two.
    /// Who chose the type stays as it was: only what it is called changed.
    func renameType(_ old: String, to new: String) {
        let name = MeetingType.tidy(new)
        guard !name.isEmpty, name != old else { return }
        refresh()  // a job may have given the type to another meeting
        for meeting in meetings {
            guard let type = meeting.type, type.name == old else { continue }
            MeetingType(name: name, source: type.source).save(in: meeting.folder)
        }
        refresh()
    }

    /// Moves the whole meeting folder to the Trash.
    func delete(_ meeting: Meeting) {
        try? FileManager.default.trashItem(at: meeting.folder, resultingItemURL: nil)
        refresh()
        search.update()
        onDeleted()
    }

    func openFolder(_ meeting: Meeting) {
        // Selected, not opened: a title ending in ".app" makes the folder something to launch.
        NSWorkspace.shared.activateFileViewerSelecting([meeting.folder])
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

    /// Runs `minutes <command> <folder> <arguments>` from the pinned backend copy.
    /// `name` is what the app calls it, when that is not the command.
    private func run(_ command: String, named name: String? = nil, on folder: URL, arguments: [String],
                     completion: ((Bool) -> Void)? = nil) {
        let key = folder.path
        guard jobs[key] == nil else { return }
        let task: Process
        do {
            task = try Backend.process(
                [command, folder.path] + arguments,
                environment: ["MINUTES_KEEP_AUDIO": Preferences.shared.keepAudio ? "1" : "0"])
        } catch {
            failures[key] = error.localizedDescription
            completion?(false)
            return
        }
        failures[key] = nil
        jobs[key] = "Starting…"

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
                let lastLine = log.split(separator: "\n").last.map(String.init) ?? "unknown error"
                // Its last steps can fail with the summary written (docs/contracts.md).
                if command == "summarize", succeeded || lastLine.hasPrefix("the summary is saved, but") {
                    self.search.summarized(folder)
                }
                if !wasCancelled && !succeeded {
                    self.failures[key] = "\(name ?? command.capitalized) failed: \(lastLine)"
                }
                self.refresh()
                // Also after a failure or Cancel. A new transcript takes its meeting out of
                // the index until the next summary, and an update made by Summarize may have
                // put back a meeting that was deleted while it ran.
                self.search.update()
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

    static func appendLog(_ text: String, to folder: URL) {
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
