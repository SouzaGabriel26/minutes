import Foundation

/// `minutes serve`, started at the first question. It ends by itself after 10 minutes
/// without one, and the next question starts it again (docs/contracts.md, "Chat").
@MainActor
final class ChatServer {
    struct Failure: LocalizedError {
        let errorDescription: String?
        init(_ message: String) { errorDescription = message }
    }

    private struct Address: Decodable {
        let port: Int
        let token: String
    }

    private var running: (process: Process, address: Task<Address, Error>)?

    /// Calls `onEvent` for each line of the answer. Returns once the stream has ended;
    /// cancelling the task closes the connection, which stops the agent.
    func ask(_ request: ChatRequest, onEvent: @escaping @MainActor (ChatEvent) -> Void) async throws {
        let body = try JSONEncoder.chat.encode(request)
        var heard = false
        for attempt in 1...3 {
            let address = try await address()
            let used = running?.process
            try Task.checkCancellation()
            do {
                return try await Self.stream(body, from: address) { event in
                    heard = true
                    onEvent(event)
                }
            } catch let error as URLError
                where [.cannotConnectToHost, .networkConnectionLost].contains(error.code) && !heard && attempt < 3 {
                // It was ending for lack of questions just as this one came. Only a refused
                // connection says it is gone: it may be writing another answer. And another
                // question may have started a new one already.
                if error.code == .cannotConnectToHost, running?.process === used { stop() }
            } catch let error as URLError where error.code != .cancelled {
                throw Failure("The answer was cut off")
            }
        }
    }

    func stop() {
        if let running { Backend.stop(running.process) }
        running = nil
    }

    // MARK: - The process

    private func address() async throws -> Address {
        if let running, running.process.isRunning { return try await running.address.value }
        let process = try Backend.process(["serve", MeetingStore.rootFolder.path])
        let output = Pipe()
        process.standardOutput = output  // the READY line, or why it could not start
        process.standardError = Self.log()
        try process.run()
        // Or the read below would not see the end of a process that failed.
        try? output.fileHandleForWriting.close()
        let address = Task {
            let text = await Self.readStart(output.fileHandleForReading)
            guard text.hasPrefix("READY "),
                  let address = try? JSONDecoder().decode(Address.self, from: Data(text.dropFirst(6).utf8)) else {
                let reason = text.split(separator: "\n").last.map(String.init)
                throw Failure("The chat could not start: \(reason ?? "see \(Self.logFile.path)")")
            }
            return address
        }
        running = (process, address)
        return try await address.value
    }

    /// The first line when it is READY, else everything until the process ends.
    private nonisolated static func readStart(_ handle: FileHandle) async -> String {
        await withCheckedContinuation { continuation in
            DispatchQueue.global().async {
                var output = Data()
                while true {
                    let chunk = handle.availableData
                    output.append(chunk)
                    let text = String(decoding: output, as: UTF8.self)
                    if chunk.isEmpty || (text.hasPrefix("READY ") && text.hasSuffix("\n")) {
                        return continuation.resume(returning: text)
                    }
                }
            }
        }
    }

    private nonisolated static let logFile = FileManager.default.homeDirectoryForCurrentUser
        .appendingPathComponent("Library/Application Support/Minutes/chat.log")

    /// The server's log, from its last start only. Errors in it can quote a meeting, so
    /// only the user can read it.
    private static func log() -> FileHandle {
        try? FileManager.default.createDirectory(at: logFile.deletingLastPathComponent(),
                                                 withIntermediateDirectories: true)
        FileManager.default.createFile(atPath: logFile.path, contents: nil, attributes: [.posixPermissions: 0o600])
        return (try? FileHandle(forWritingTo: logFile)) ?? .nullDevice
    }

    // MARK: - The stream

    private static let session: URLSession = {
        let configuration = URLSessionConfiguration.ephemeral
        configuration.connectionProxyDictionary = [:]  // it is on this Mac
        // Between two lines. The server gives up on a question after 2 minutes.
        configuration.timeoutIntervalForRequest = 180
        return URLSession(configuration: configuration)
    }()

    private nonisolated static func stream(_ body: Data, from address: Address,
                                           onEvent: @MainActor (ChatEvent) -> Void) async throws {
        var request = URLRequest(url: URL(string: "http://127.0.0.1:\(address.port)/ask")!)
        request.httpMethod = "POST"
        request.httpBody = body
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.setValue("Bearer \(address.token)", forHTTPHeaderField: "Authorization")
        let (bytes, response) = try await session.bytes(for: request)
        let status = (response as? HTTPURLResponse)?.statusCode ?? 0
        guard status == 200 else {
            // The app builds the rest of the body, so only the question's length can be wrong.
            throw Failure(status == 422 ? "The question is too long" : "The chat answered with an error (\(status))")
        }
        // Not `bytes.lines`, which also cuts at characters that JSON leaves inside a string.
        var line = Data()
        for try await byte in bytes {
            guard byte == UInt8(ascii: "\n") else {
                line.append(byte)
                continue
            }
            if let event = ChatEvent(line: line) { await onEvent(event) }
            line.removeAll(keepingCapacity: true)
        }
    }
}
