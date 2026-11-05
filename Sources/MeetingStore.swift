import AppKit
import Foundation

struct Meeting: Identifiable, Hashable {
    let folder: URL
    let title: String
    let startedAt: Date?
    let language: String
    let hasTranscript: Bool
    let hasSummary: Bool
    var id: String { folder.path }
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
                hasSummary: fm.fileExists(atPath: folder.appendingPathComponent("summary.md").path))
        }
        .sorted { ($0.startedAt ?? .distantPast) > ($1.startedAt ?? .distantPast) }
    }

    func transcribe(_ meeting: Meeting) {
        run("transcribe", on: meeting.folder, arguments: [meeting.language])
    }

    func transcribe(folder: URL, language: String) {
        run("transcribe", on: folder, arguments: [language])
    }

    func summarize(_ meeting: Meeting) {
        run("summarize", on: meeting.folder, arguments: [])
    }

    func open(_ file: String, in meeting: Meeting) {
        NSWorkspace.shared.open(meeting.folder.appendingPathComponent(file))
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

    private func run(_ script: String, on folder: URL, arguments: [String]) {
        let key = folder.path
        guard jobs[key] == nil else { return }
        guard let scriptURL = Bundle.main.url(forResource: script, withExtension: "sh") else {
            failures[key] = "\(script).sh is missing from the app bundle"
            return
        }
        failures[key] = nil
        jobs[key] = "Starting…"

        let task = Process()
        task.executableURL = URL(fileURLWithPath: "/bin/bash")
        task.arguments = [scriptURL.path, folder.path] + arguments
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
                Self.appendLog(log, to: folder)
                self.jobs[key] = nil
                if task.terminationStatus != 0 {
                    let lastLine = log.split(separator: "\n").last.map(String.init) ?? "unknown error"
                    self.failures[key] = "\(script.capitalized) failed: \(lastLine)"
                }
                self.refresh()
            }
        }
        do {
            try task.run()
        } catch {
            jobs[key] = nil
            failures[key] = error.localizedDescription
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
