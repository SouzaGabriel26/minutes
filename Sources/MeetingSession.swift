import AppKit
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

@MainActor
final class MeetingSession: ObservableObject {
    enum State: Equatable {
        case idle
        case recording(since: Date)
        case processing(step: String)
        case done
        case failed(String)
    }

    @Published var title = ""
    @Published var language = TranscriptLanguage.auto
    @Published private(set) var state = State.idle
    @Published private(set) var notes: [Note] = []
    @Published private(set) var folder: URL?

    private let mic = MicRecorder()
    private let system = SystemAudioRecorder()

    /// build.sh stores <repo>/recordings in Info.plist; fall back to ~/Documents/Minutes.
    static let rootFolder: URL = {
        if let path = Bundle.main.object(forInfoDictionaryKey: "MinutesRecordingsFolder") as? String {
            return URL(fileURLWithPath: path, isDirectory: true)
        }
        return FileManager.default.homeDirectoryForCurrentUser
            .appendingPathComponent("Documents/Minutes", isDirectory: true)
    }()

    var isRecording: Bool {
        if case .recording = state { return true }
        return false
    }

    var isBusy: Bool {
        if case .processing = state { return true }
        return false
    }

    func start() async {
        guard await MicRecorder.requestPermission() else {
            state = .failed("Microphone access denied. Enable it in System Settings → Privacy & Security → Microphone.")
            return
        }
        let startedAt = Date()
        let stamp = startedAt.formatted(.iso8601.year().month().day().dateSeparator(.dash)) + " "
            + startedAt.formatted(.dateTime.hour(.twoDigits(amPM: .omitted)).minute(.twoDigits))
                .replacingOccurrences(of: ":", with: "h")
        let name = title.trimmingCharacters(in: .whitespaces).isEmpty ? "Meeting" : title
        let folder = Self.rootFolder.appendingPathComponent("\(stamp) \(sanitized(name))", isDirectory: true)
        let audio = folder.appendingPathComponent("audio", isDirectory: true)

        do {
            try FileManager.default.createDirectory(at: audio, withIntermediateDirectories: true)
            try system.start(writingTo: audio.appendingPathComponent("them.0.caf"))
            try mic.start(in: audio, meetingStart: startedAt)
        } catch {
            mic.stop()
            system.stop()
            state = .failed(error.localizedDescription)
            return
        }
        self.folder = folder
        notes = []
        state = .recording(since: startedAt)
        writeMeta(startedAt: startedAt)
        saveNotes()
    }

    func stop() {
        guard isRecording else { return }
        mic.stop()
        system.stop()
        saveNotes()
        process()
    }

    func addNote(_ text: String) {
        guard case .recording(let since) = state else { return }
        let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return }
        notes.append(Note(elapsed: Date().timeIntervalSince(since), text: trimmed))
        saveNotes()
    }

    func deleteNote(_ note: Note) {
        notes.removeAll { $0.id == note.id }
        saveNotes()
    }

    func reprocess() {
        guard folder != nil, !isRecording, !isBusy else { return }
        process()
    }

    func reset() {
        guard !isRecording, !isBusy else { return }
        state = .idle
        notes = []
        title = ""
        folder = nil
    }

    func openFolder() {
        if let folder { NSWorkspace.shared.open(folder) }
    }

    func openSummary() {
        guard let folder else { return }
        let summary = folder.appendingPathComponent("summary.md")
        let transcript = folder.appendingPathComponent("transcript.md")
        NSWorkspace.shared.open(FileManager.default.fileExists(atPath: summary.path) ? summary : transcript)
    }

    // MARK: - Files

    private func writeMeta(startedAt: Date) {
        guard let folder else { return }
        let meta: [String: Any] = [
            "title": title.isEmpty ? "Meeting" : title,
            "startedAt": startedAt.ISO8601Format(),
            "language": language.rawValue,
        ]
        if let data = try? JSONSerialization.data(withJSONObject: meta, options: [.prettyPrinted]) {
            try? data.write(to: folder.appendingPathComponent("meta.json"))
        }
    }

    private func saveNotes() {
        guard let folder else { return }
        var text = "# Notes — \(title.isEmpty ? "Meeting" : title)\n\n"
        for note in notes {
            text += "- [\(formatElapsed(note.elapsed))] \(note.text)\n"
        }
        try? text.write(to: folder.appendingPathComponent("notes.md"), atomically: true, encoding: .utf8)
    }

    // MARK: - Transcription + summary

    private func process() {
        guard let folder,
              let script = Bundle.main.url(forResource: "process", withExtension: "sh") else {
            state = .failed("process.sh is missing from the app bundle")
            return
        }
        state = .processing(step: "Starting…")

        let task = Process()
        task.executableURL = URL(fileURLWithPath: "/bin/bash")
        task.arguments = [script.path, folder.path, language.rawValue]
        let pipe = Pipe()
        task.standardOutput = pipe
        task.standardError = pipe

        var log = ""
        pipe.fileHandleForReading.readabilityHandler = { handle in
            guard let chunk = String(data: handle.availableData, encoding: .utf8), !chunk.isEmpty else { return }
            Task { @MainActor in
                log += chunk
                for line in chunk.split(separator: "\n") where line.hasPrefix("STATUS ") {
                    self.state = .processing(step: String(line.dropFirst(7)))
                }
            }
        }
        task.terminationHandler = { task in
            pipe.fileHandleForReading.readabilityHandler = nil
            Task { @MainActor in
                try? log.write(to: folder.appendingPathComponent("process.log"), atomically: true, encoding: .utf8)
                if task.terminationStatus == 0 {
                    self.state = .done
                } else {
                    let lastLine = log.split(separator: "\n").last.map(String.init) ?? "unknown error"
                    self.state = .failed("Processing failed: \(lastLine) (see process.log)")
                }
            }
        }
        do {
            try task.run()
        } catch {
            state = .failed(error.localizedDescription)
        }
    }

    private func sanitized(_ name: String) -> String {
        String(name.map { "/:\\".contains($0) ? "-" : $0 }.prefix(60))
    }
}

func formatElapsed(_ interval: TimeInterval) -> String {
    let total = Int(interval)
    return String(format: "%02d:%02d:%02d", total / 3600, total / 60 % 60, total % 60)
}
