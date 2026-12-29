import Foundation

/// How the app starts and stops the pinned copy of the backend, for its jobs and for the chat.
enum Backend {
    /// frontend/build.sh stores the pinned copy of backend/ it built for this app in
    /// Info.plist. Read once, at launch.
    private static let folder: URL? = (Bundle.main.object(forInfoDictionaryKey: "MinutesPipelineFolder") as? String)
        .map { URL(fileURLWithPath: $0, isDirectory: true) }

    /// Python puts the command in its own process group before running it, so `stop`
    /// ends the whole tree at once. Foundation's Process can't.
    private static let launcher = "import os, sys; os.setpgid(0, 0); os.execv(sys.argv[1], sys.argv[1:])"

    struct Missing: LocalizedError {
        // No key: built before the backend copy existed. A missing file: the copy
        // was removed by a later build while this app kept running.
        var errorDescription: String? {
            "The app's backend is missing: quit and reopen Minutes, or run frontend/build.sh"
        }
    }

    /// `minutes <arguments>`, ready to run.
    static func process(_ arguments: [String], environment extra: [String: String] = [:]) throws -> Process {
        guard let minutes = folder?.appendingPathComponent("backend/.venv/bin/minutes"),
              FileManager.default.isExecutableFile(atPath: minutes.path) else { throw Missing() }
        let task = Process()
        task.executableURL = URL(fileURLWithPath: "/usr/bin/python3")
        task.arguments = ["-I", "-c", launcher, minutes.path] + arguments
        var environment = ProcessInfo.processInfo.environment.merging(extra) { $1 }
        // Output must reach the app as it is printed, not when a pipe buffer fills.
        environment["PYTHONUNBUFFERED"] = "1"
        // The venv's Python runs without -I, so nothing from launchctl may redirect it.
        environment["PYTHONPATH"] = nil
        environment["PYTHONHOME"] = nil
        task.environment = environment
        return task
    }

    static let support = FileManager.default.homeDirectoryForCurrentUser
        .appendingPathComponent("Library/Application Support/Minutes", isDirectory: true)

    /// A command's log, from its last start only. Errors in it can quote a meeting, so
    /// only the user can read it.
    static func log(at file: URL) -> FileHandle {
        try? FileManager.default.createDirectory(at: file.deletingLastPathComponent(), withIntermediateDirectories: true)
        FileManager.default.createFile(atPath: file.path, contents: nil, attributes: [.posixPermissions: 0o600])
        return (try? FileHandle(forWritingTo: file)) ?? .nullDevice
    }

    /// Stops a running command with everything it started (whisper-cli, speech, claude…).
    static func stop(_ process: Process) {
        guard process.isRunning else { return }
        let pid = process.processIdentifier
        if kill(-pid, SIGTERM) != 0 {
            // The launcher hasn't created the group yet: stop it before it
            // starts the command, and the group in case it just did.
            process.terminate()
            kill(-pid, SIGTERM)
        }
    }
}
