import Combine
import Foundation

/// The conversations with the meetings, and the answers being written. Each conversation
/// is a file in `.chats`, next to the meetings and as private as they are.
@MainActor
final class ChatStore: ObservableObject {
    /// The last one asked in comes first.
    @Published private(set) var conversations: [Conversation] = []

    private let server = ChatServer()
    /// By exchange.
    private var answers: [UUID: Task<Void, Never>] = [:]
    private static let folder = MeetingStore.rootFolder.appendingPathComponent(".chats", isDirectory: true)

    init() {
        let files = (try? FileManager.default.contentsOfDirectory(at: Self.folder, includingPropertiesForKeys: nil)) ?? []
        conversations = files.filter { $0.pathExtension == "json" }.compactMap { file in
            guard let data = try? Data(contentsOf: file),
                  var conversation = try? JSONDecoder.chat.decode(Conversation.self, from: data) else { return nil }
            // The app ended while it was being answered.
            for i in conversation.exchanges.indices where conversation.exchanges[i].status == .answering {
                conversation.exchanges[i].status = .stopped
            }
            return conversation
        }
        .sorted { $0.lastAskedAt > $1.lastAskedAt }
    }

    /// Asks in a conversation, or starts one, and returns its id. nil when there is
    /// nothing to ask, or the conversation is still waiting for an answer.
    @discardableResult
    func ask(_ text: String, in id: UUID? = nil) -> UUID? {
        let question = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !question.isEmpty else { return nil }
        var conversation = Conversation(exchanges: [])
        if let id {
            guard let index = conversations.firstIndex(where: { $0.id == id }),
                  !conversations[index].isAnswering else { return nil }
            conversation = conversations.remove(at: index)
        }
        let request = ChatRequest(question: question, earlier: conversation.exchanges)
        let exchange = Exchange(question: question)
        conversation.exchanges.append(exchange)
        conversations.insert(conversation, at: 0)
        save(conversation)

        answers[exchange.id] = Task {
            var failure: String?
            do {
                try await server.ask(request) { self.receive($0, for: exchange.id) }
                // The server stopped before the last line.
                failure = "The answer was cut off"
            } catch {
                failure = error.localizedDescription
            }
            // Nothing to do when the last line, or Stop, already ended it.
            finish(exchange.id) {
                $0.status = .failed
                $0.error = failure
            }
        }
        return conversation.id
    }

    /// Asks the last question again, in place of the answer it got.
    func askAgain(in id: UUID) {
        guard let index = conversations.firstIndex(where: { $0.id == id }),
              !conversations[index].isAnswering,
              let last = conversations[index].exchanges.popLast() else { return }
        ask(last.question, in: id)
    }

    /// Stops the answer being written and keeps what there is of it.
    func stop(_ id: UUID) {
        guard let last = conversations.first(where: { $0.id == id })?.exchanges.last else { return }
        finish(last.id) { $0.status = .stopped }
    }

    func delete(_ id: UUID) {
        stop(id)
        conversations.removeAll { $0.id == id }
        try? FileManager.default.removeItem(at: Self.file(id))
    }

    /// Called as the app quits.
    func prepareToQuit() {
        conversations.map(\.id).forEach(stop)
        server.stop()
    }

    // MARK: - An answer

    private func receive(_ event: ChatEvent, for exchange: UUID) {
        switch event {
        case .step(let label): update(exchange) { $0.steps.append(label) }
        case .text(let text): update(exchange) { $0.text += text }
        case .answer(let outcome, let text, let sources):
            finish(exchange) {
                $0.status = .done
                $0.outcome = outcome
                $0.text = text
                $0.sources = sources
            }
        case .error(let message, let noIndex):
            finish(exchange) {
                $0.status = .failed
                $0.error = message
                $0.noIndex = noIndex
            }
        }
    }

    /// Only while it is being answered, so nothing that comes after Stop changes it.
    @discardableResult
    private func update(_ exchange: UUID, _ change: (inout Exchange) -> Void) -> Conversation? {
        for c in conversations.indices {
            guard let e = conversations[c].exchanges.lastIndex(where: { $0.id == exchange }) else { continue }
            guard conversations[c].exchanges[e].status == .answering else { return nil }
            change(&conversations[c].exchanges[e])
            return conversations[c]
        }
        return nil
    }

    private func finish(_ exchange: UUID, _ change: (inout Exchange) -> Void) {
        let conversation = update(exchange) {
            change(&$0)
            // The sources come with the last line, so in a cut answer the `[n]` name nothing.
            if $0.status != .done { $0.text = $0.text.replacing(#/ ?\[\d{1,3}\]/#, with: "") }
        }
        if let conversation { save(conversation) }
        answers.removeValue(forKey: exchange)?.cancel()
    }

    // MARK: - Files

    private static func file(_ id: UUID) -> URL {
        folder.appendingPathComponent("\(id.uuidString).json")
    }

    private func save(_ conversation: Conversation) {
        do {
            try FileManager.default.createDirectory(at: Self.folder, withIntermediateDirectories: true)
            try JSONEncoder.chat.encode(conversation).write(to: Self.file(conversation.id), options: .atomic)
        } catch {
            NSLog("Minutes could not save a chat: %@", error.localizedDescription)
        }
    }
}
