import Foundation

/// Keeps the search index in step with what the user changes in the app, with
/// `minutes index`, and gets older meetings ready for questions, with `minutes prepare`.
/// Summarize does both by itself for its meeting (docs/contracts.md, "Search index").
/// One command runs at a time, and none belongs to a meeting.
@MainActor
final class SearchUpdater: ObservableObject {
    /// Why the last update failed: search may still show what the user deleted.
    @Published private(set) var updateFailure: String?
    /// Folder names of the meetings that are out of search because they were transcribed again
    /// after their summary (or their transcript was edited), as the last command that worked saw them.
    @Published private(set) var outdated: Set<String> = []
    /// The current step of getting the meetings ready, from the click until it ends.
    @Published private(set) var preparing: String?
    @Published private(set) var prepareFailure: String?
    /// The meetings may have new types.
    var onPrepared: () -> Void = {}

    /// What is inside is the backend's: the app only looks at whether it is there, and when
    /// it last changed.
    nonisolated static let index = MeetingStore.rootFolder.appendingPathComponent(".search-index.sqlite3")
    private static let log = Backend.support.appendingPathComponent("index.log")

    private var isRunning = false
    /// The running command may have read them before their new summary.
    private var summarizedMeanwhile: Set<String> = []
    private var needsUpdate = false
    private var needsPrepare = false
    /// The `minutes prepare` that is running.
    private var prepareProcess: Process?
    private var cancelled = false
    private var delay: Task<Void, Never>?

    /// Something in the meetings changed. Changes made in a row, such as naming several
    /// voices, are one update.
    func update() {
        // Nothing to correct. The first Summarize makes it.
        guard FileManager.default.fileExists(atPath: Self.index.path) else {
            updateFailure = nil
            outdated = []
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

    /// Finds the type of every summarized meeting without one, which uses the user's plan,
    /// and puts them all in the index.
    func prepare() {
        guard preparing == nil else { return }
        prepareFailure = nil
        cancelled = false
        preparing = "Starting…"
        needsPrepare = true
        startNext()
    }

    /// The types already found stay.
    func cancelPrepare() {
        guard preparing != nil else { return }
        if needsPrepare {  // waiting for an update to end
            needsPrepare = false
            preparing = nil
            return
        }
        cancelled = true
        preparing = "Cancelling…"
        if let prepareProcess { Backend.stop(prepareProcess) }
    }

    /// Called as the app quits. An update cut short is made at the next start.
    func prepareToQuit() {
        delay?.cancel()
        needsUpdate = false
        cancelPrepare()
    }

    /// Its summary is about its transcript again. Said at once, so that nobody pays for
    /// another one while the update that follows is still running.
    func summarized(_ folder: URL) {
        outdated.remove(folder.lastPathComponent)
        if isRunning { summarizedMeanwhile.insert(folder.lastPathComponent) }
    }

    private func startNext() {
        guard !isRunning else { return }
        summarizedMeanwhile = []
        if needsUpdate {
            // Cleared before it starts: it may have already gone past a change made while
            // it runs, so that one needs another update.
            needsUpdate = false
            isRunning = true
            Task {
                updateFailure = await run("index")
                isRunning = false
                startNext()
            }
        } else if needsPrepare {
            needsPrepare = false
            isRunning = true
            Task {
                let failure = await run("prepare", onStart: { process in
                    self.prepareProcess = process
                    if self.cancelled { Backend.stop(process) }
                }, onStatus: { status in
                    if !self.cancelled { self.preparing = status }
                })
                prepareProcess = nil
                prepareFailure = cancelled ? nil : failure
                if failure == nil {
                    updateFailure = nil  // it ends with the same update
                } else {
                    update()  // tells a failed update from types that were not found
                }
                preparing = nil
                isRunning = false
                onPrepared()
                startNext()
            }
        }
    }

    /// Runs `minutes <command> <recordings>` and returns why it failed, if it did.
    private func run(_ command: String, onStart: (Process) -> Void = { _ in },
                     onStatus: (String) -> Void = { _ in }) async -> String? {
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
            onStart(process)
            // Or the loop below would not see the end of the output.
            try? output.fileHandleForWriting.close()
            var last = ""
            for try await line in output.fileHandleForReading.bytes.lines {
                last = line
                if line.hasPrefix("STATUS ") {
                    onStatus(String(line.dropFirst(7)))
                } else if line.hasPrefix("OUTDATED "),
                          let folders = try? JSONDecoder().decode([String].self, from: Data(line.dropFirst(9).utf8)) {
                    outdated = Set(folders).subtracting(summarizedMeanwhile)
                }
            }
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
