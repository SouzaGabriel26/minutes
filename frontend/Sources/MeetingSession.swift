import Foundation

struct Note: Identifiable {
    let id = UUID()
    let elapsed: TimeInterval
    var text: String
}

enum TranscriptLanguage: String, CaseIterable, Identifiable {
    case auto, pt, en
    var id: String { rawValue }
    var label: String {
        switch self {
        case .auto: "Auto"
        case .pt: "Português"
        case .en: "English"
        }
    }
}

/// Text being typed. By itself, so that a letter redraws its field and not the page behind it.
final class Draft: ObservableObject {
    @Published var text = ""
}

/// The meeting being recorded right now. Stop only closes the files: the user
/// starts transcription from the meeting, when the Mac can spare the work. With
/// "Transcribe during the meeting" on, part of it is done by then (`EarlyTranscriber`).
@MainActor
final class MeetingSession: ObservableObject {
    enum State: Equatable {
        case idle
        case recording(since: Date)
        case failed(String)
    }

    @Published var title = "" {
        didSet { saveDetails() }
    }
    @Published var language = TranscriptLanguage.auto {
        didSet { saveDetails() }
    }
    @Published private(set) var state = State.idle
    @Published private(set) var notes: [Note] = []
    /// The note being typed, in the window or in the small recorder.
    let draft = Draft()

    let mic = MicRecorder()
    let system = SystemAudioRecorder()
    private let store: MeetingStore
    private let early: EarlyTranscriber
    private var folder: URL?
    /// The title in the folder's name.
    private var startedAs = ""

    init(store: MeetingStore, health: SystemHealth) {
        self.store = store
        early = EarlyTranscriber(health: health)
    }

    var isRecording: Bool {
        if case .recording = state { return true }
        return false
    }

    /// The window, the menu bar and the Dock can all call Start, and the
    /// permission prompt leaves time for a second click before state changes.
    private var starting = false

    func start() async {
        guard !isRecording, !starting else { return }
        starting = true
        defer { starting = false }
        guard await MicRecorder.requestPermission() else {
            state = .failed("Microphone access denied. Enable it in System Settings → Privacy & Security → Microphone.")
            return
        }
        MeetingStore.protectRootFolder()  // it may have been deleted since launch
        let startedAt = Date()
        let folder = Self.unusedFolder("\(Self.stamp(startedAt)) \(sanitized(displayTitle))")
        let audio = folder.appendingPathComponent("audio", isDirectory: true)

        do {
            try FileManager.default.createDirectory(at: audio, withIntermediateDirectories: true)
            try system.start(in: audio, meetingStart: startedAt)
            try mic.start(in: audio, meetingStart: startedAt)
        } catch {
            mic.stop()
            system.stop()
            // Made by this call, and with no meta.json nothing would ever list it.
            try? FileManager.default.removeItem(at: folder)
            state = .failed(error.localizedDescription)
            return
        }
        self.folder = folder
        startedAs = sanitized(displayTitle)
        notes = []
        state = .recording(since: startedAt)
        writeMeta(startedAt: startedAt)
        saveNotes()
        store.recordingFolder = folder.path
        store.refresh()
        early.start(folder: folder, since: startedAt,
                    language: { [weak self] in self?.language.rawValue ?? "auto" },
                    isBusy: { [weak store] in store?.isTranscribing ?? false })
    }

    /// Returns the folder of the meeting that just ended.
    @discardableResult
    func stop() -> URL? {
        guard case .recording(let startedAt) = state, let folder else { return nil }
        early.stop()
        addDraft()  // typed, but without the Enter; first, since closing the audio can take a while
        mic.stop()
        system.stop()
        saveNotes()
        writeMeta(startedAt: startedAt, endedAt: Date())
        state = .idle
        let finalTitle = displayTitle
        title = ""
        notes = []
        self.folder = nil
        let saved = named(folder, startedAt: startedAt, title: finalTitle)
        store.lastRecorded = saved.path
        store.refresh()
        store.recordingFolder = nil
        return saved
    }

    /// The title is typed after the folder was made, so Stop puts it in the folder's name.
    private func named(_ folder: URL, startedAt: Date, title: String) -> URL {
        let name = "\(Self.stamp(startedAt)) \(sanitized(title))"
        guard sanitized(title) != startedAs else { return folder }
        let renamed = Self.unusedFolder(name)
        do {
            try FileManager.default.moveItem(at: folder, to: renamed)
            return renamed
        } catch {
            return folder  // only its name is out of date
        }
    }

    private static func stamp(_ date: Date) -> String {
        date.formatted(Date.ISO8601FormatStyle(timeZone: .current).year().month().day()) + " "
            + date.formatted(.dateTime.hour(.twoDigits(amPM: .omitted)).minute(.twoDigits))
                .replacingOccurrences(of: ":", with: "h")
    }

    /// Two meetings in the same minute must not share a folder: "… Meeting", "… Meeting 2".
    private static func unusedFolder(_ name: String) -> URL {
        let root = MeetingStore.rootFolder
        var folder = root.appendingPathComponent(name, isDirectory: true)
        var number = 2
        while FileManager.default.fileExists(atPath: folder.path) {
            folder = root.appendingPathComponent("\(name) \(number)", isDirectory: true)
            number += 1
        }
        return folder
    }

    /// The title and the language can change while recording. Stop saves them too.
    func saveDetails() {
        if case .recording(let since) = state { writeMeta(startedAt: since) }
    }

    func dismissError() {
        if case .failed = state { state = .idle }
    }

    func addDraft() {
        guard case .recording(let since) = state else { return }
        let trimmed = draft.text.trimmingCharacters(in: .whitespacesAndNewlines)
        draft.text = ""
        guard !trimmed.isEmpty else { return }
        notes.append(Note(elapsed: Date().timeIntervalSince(since), text: trimmed))
        saveNotes()
    }

    func deleteNote(_ note: Note) {
        notes.removeAll { $0.id == note.id }
        saveNotes()
    }

    /// Problems with the recording itself, checked while it runs.
    func captureIssues(now: Date) -> [HealthIssue] {
        guard case .recording(let since) = state else { return [] }
        var issues: [HealthIssue] = []
        let them = system.stats.snapshot
        let me = mic.stats.snapshot

        let segmentElapsed = now.timeIntervalSince(them.segmentStartedAt)
        if segmentElapsed > 10, abs(them.secondsWritten / segmentElapsed - 1) > 0.1 {
            issues.append(HealthIssue(
                id: "them-speed", severity: .critical,
                title: "Computer audio is recording at the wrong speed",
                advice: "Stop and start the recording again. Details are in audio/capture.log."))
        }
        let themSilence = now.timeIntervalSince(them.lastSoundAt ?? since)
        if themSilence > 90 {
            issues.append(HealthIssue(
                id: "them-silent", severity: .warning,
                title: "No computer audio for \(Int(themSilence / 60) + 1) min",
                advice: "If people are talking, allow Minutes in System Settings → Privacy & Security → Screen & System Audio Recording."))
        }
        let meSilence = now.timeIntervalSince(me.lastSoundAt ?? since)
        if meSilence > 90 {
            issues.append(HealthIssue(
                id: "me-silent", severity: .info,
                title: "Your microphone has been silent for \(Int(meSilence / 60) + 1) min",
                advice: "That's fine if you're listening. If you're talking, check the input device in System Settings → Sound."))
        }
        return issues
    }

    // MARK: - Files

    var displayTitle: String {
        let trimmed = title.trimmingCharacters(in: .whitespaces)
        return trimmed.isEmpty ? "Meeting" : trimmed
    }

    /// endedAt is written on Stop, so a meeting cut short by a crash has none.
    private func writeMeta(startedAt: Date, endedAt: Date? = nil) {
        guard let folder else { return }
        var meta: [String: Any] = [
            "title": displayTitle,
            "startedAt": startedAt.ISO8601Format(),
            "language": language.rawValue,
        ]
        if let endedAt { meta["endedAt"] = endedAt.ISO8601Format() }
        // Stop rewrites the file: keep attendees typed while recording.
        let url = folder.appendingPathComponent("meta.json")
        if let old = try? Data(contentsOf: url),
           let previous = try? JSONSerialization.jsonObject(with: old) as? [String: Any],
           let attendees = previous["attendees"] as? [String] {
            meta["attendees"] = attendees
        }
        if let data = try? JSONSerialization.data(withJSONObject: meta, options: [.prettyPrinted]) {
            // Atomic: Stop rewrites the file, and a torn meta.json would hide the meeting.
            try? data.write(to: url, options: .atomic)
        }
    }

    private func saveNotes() {
        guard let folder else { return }
        var text = "# Notes — \(displayTitle)\n\n"
        for note in notes {
            text += "- [\(formatElapsed(note.elapsed))] \(note.text)\n"
        }
        try? text.write(to: folder.appendingPathComponent("notes.md"), atomically: true, encoding: .utf8)
    }

    private func sanitized(_ name: String) -> String {
        String(name.map { "/:\\".contains($0) ? "-" : $0 }.prefix(60))
    }
}

func formatElapsed(_ interval: TimeInterval) -> String {
    let total = Int(interval)
    return String(format: "%02d:%02d:%02d", total / 3600, total / 60 % 60, total % 60)
}

/// "45 min", "1 h 05 min": how long a meeting lasted, at a glance.
func formatDuration(_ interval: TimeInterval) -> String {
    let minutes = max(1, Int((interval / 60).rounded()))
    return minutes < 60 ? "\(minutes) min" : String(format: "%d h %02d min", minutes / 60, minutes % 60)
}
