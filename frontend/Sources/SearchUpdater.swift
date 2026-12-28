import Foundation

/// Keeps the search index in step with what the user changes in the app, with
/// `minutes index`. Summarize updates it by itself (docs/contracts.md, "Search index").
/// One command runs at a time, and none belongs to a meeting.
@MainActor
final class SearchUpdater: ObservableObject {
    /// Why the last update failed: search may still show what the user deleted.
    @Published private(set) var updateFailure: String?

    /// What is inside is the backend's: the app only looks at whether it is there, and when
    /// it last changed.
    nonisolated static let index = MeetingStore.rootFolder.appendingPathComponent(".search-index.sqlite3")
    private static let log = Backend.support.appendingPathComponent("index.log")

    private var isRunning = false
    private var needsUpdate = false
    private var delay: Task<Void, Never>?

    /// Something in the meetings changed. Changes made in a row, such as naming several
    /// voices, are one update.
    func update() {
        // Nothing to correct. The first Summarize makes it.
        guard FileManager.default.fileExists(atPath: Self.index.path) else {
            updateFailure = nil
            return
        }
        delay?.cancel()
        delay = Task {
            try? await Task.sleep(for: .seconds(1))
            guard !Task.isCancelled else { return }
            needsUpdate = true
            startNext()
        }
    }

    private func startNext() {
        // A change made while it runs may be one it has already gone past, so it runs again.
        guard !isRunning, needsUpdate else { return }
        needsUpdate = false
        isRunning = true
        Task {
            updateFailure = await run("index")
            isRunning = false
            startNext()
        }
    }

    /// Runs `minutes <command> <recordings>` and returns why it failed, if it did.
    private func run(_ command: String) async -> String? {
        do {
            let process = try Backend.process([command, MeetingStore.rootFolder.path])
            let output = Pipe()
            process.standardOutput = output
            process.standardError = Backend.log(at: Self.log)
            let ended = AsyncStream<Int32> { continuation in
                process.terminationHandler = {
                    continuation.yield($0.terminationStatus)
                    continuation.finish()
                }
            }
            try process.run()
            // Or the loop below would not see the end of the output.
            try? output.fileHandleForWriting.close()
            var last = ""
            for try await line in output.fileHandleForReading.bytes.lines { last = line }
            for await status in ended where status != 0 {
                // It ends with the reason, unless it was killed or crashed.
                return last.isEmpty || last.hasPrefix("STATUS ") ? "see \(Self.log.path)" : last
            }
            return nil
        } catch {
            return error.localizedDescription
        }
    }
}
