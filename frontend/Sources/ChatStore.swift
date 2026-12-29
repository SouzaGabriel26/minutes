import Combine
import Foundation

/// The conversations with the meetings, and the answers being written. Each conversation
/// is a file in `.chats`, next to the meetings and as private as they are. `minutes serve`
/// writes them, since it answers with what was said before; the app reads them when it
/// starts and deletes them, and shows the answers as they come. After an answer it reads
/// only the usage again. A meeting has at most one conversation of its own, which goes away
/// with it.
@MainActor
final class ChatStore: ObservableObject {
    /// The last one asked in comes first.
    @Published private(set) var conversations: [Conversation] = []

    private let server = ChatServer()
    /// By exchange.
    private var answers: [UUID: Task<Void, Never>] = [:]
    /// Text that came and is not on the screen yet, by exchange.
    private var unshown: [UUID: String] = [:]
    /// By conversation.
    private var usageReads: [UUID: Task<Void, Never>] = [:]
    private static let folder = MeetingStore.rootFolder.appendingPathComponent(".chats", isDirectory: true)

    init() {
        let files = (try? FileManager.default.contentsOfDirectory(at: Self.folder, includingPropertiesForKeys: nil)) ?? []
        conversations = files.filter { $0.pathExtension == "json" }.compactMap { file in
            guard let data = try? Data(contentsOf: file),
                  var conversation = try? JSONDecoder.chat.decode(Conversation.self, from: data) else { return nil }
            // The server ended while it was being answered.
            for i in conversation.exchanges.indices where conversation.exchanges[i].status == .answering {
                conversation.exchanges[i].status = .stopped
            }
            return conversation
        }
        .sorted { $0.lastAskedAt > $1.lastAskedAt }
        // A meeting may have been deleted in Finder.
        deleteChatsOfDeletedMeetings()
    }

    /// The conversations with every meeting, which Chats lists.
    var home: [Conversation] { conversations.filter { $0.meetingId == nil } }

    /// The conversation inside a meeting.
    func conversation(in meeting: Meeting) -> Conversation? {
        conversations.first { $0.meetingId == meeting.folder.lastPathComponent }
    }

    /// Asks inside a meeting, in its conversation. False when nothing was asked, as below.
    func ask(_ text: String, inside meeting: Meeting) -> Bool {
        if let open = conversation(in: meeting) { return ask(text, in: open.id) != nil }
        return ask(text, in: nil, replacing: [], meetingId: meeting.folder.lastPathComponent) != nil
    }

    /// Asks in a conversation, or starts one with every meeting, and returns its id. nil when
    /// there is nothing to ask, or the conversation is still waiting for an answer.
    @discardableResult
    func ask(_ text: String, in id: UUID? = nil) -> UUID? {
        // An answer that was asked again may still be in the file, when its question never got
        // to the server. The server looks only at the last one there.
        let last = conversations.first { $0.id == id }?.exchanges.last
        return ask(text, in: id, replacing: last?.replaces ?? [])
    }

    /// `meetingId` is for a new conversation: one that exists stays where it was started.
    private func ask(_ text: String, in id: UUID?, replacing: [UUID], meetingId: String? = nil) -> UUID? {
        let question = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !question.isEmpty else { return nil }
        var conversation = Conversation(exchanges: [], meetingId: meetingId)
        if let id {
            guard let index = conversations.firstIndex(where: { $0.id == id }),
                  !conversations[index].isAnswering else { return nil }
            conversation = conversations.remove(at: index)
        }
        var exchange = Exchange(question: question)
        exchange.replaces = replacing
        let request = ChatRequest(conversationId: conversation.id, exchangeId: exchange.id,
                                  question: question, meetingId: conversation.meetingId, replaces: replacing)
        conversation.exchanges.append(exchange)
        conversations.insert(conversation, at: 0)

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
        // The ones it replaced too: this one is in the file only if its question got there.
        _ = ask(last.question, in: id, replacing: (last.replaces ?? []) + [last.id])
    }

    /// Stops the answer being written and keeps what there is of it.
    func stop(_ id: UUID) {
        guard let last = conversations.first(where: { $0.id == id })?.exchanges.last else { return }
        finish(last.id) { $0.status = .stopped }
    }

    func delete(_ id: UUID) {
        stop(id)
        usageReads.removeValue(forKey: id)?.cancel()
        conversations.removeAll { $0.id == id }
        try? FileManager.default.removeItem(at: Self.file(id))
    }

    /// Looks at the folders: a meeting that could not be moved to the Trash keeps its chat.
    func deleteChatsOfDeletedMeetings() {
        for conversation in conversations {
            guard let meeting = conversation.meetingId,
                  !FileManager.default.fileExists(atPath: MeetingStore.rootFolder.appendingPathComponent(meeting).path)
            else { continue }
            delete(conversation.id)
        }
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
        case .text(let text): add(text, to: exchange)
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

    /// The text can come in many small pieces, and each change draws the whole answer again.
    /// Drawing after every piece can take longer than the answer takes to come, so they are
    /// joined and shown at most 10 times a second.
    private func add(_ text: String, to exchange: UUID) {
        if let waiting = unshown[exchange] {
            unshown[exchange] = waiting + text
            return
        }
        unshown[exchange] = text
        Task {
            try? await Task.sleep(for: .milliseconds(100))
            show(exchange)
        }
    }

    private func show(_ exchange: UUID) {
        guard let text = unshown.removeValue(forKey: exchange) else { return }
        update(exchange) { $0.text += text }
    }

    /// Only while it is being answered, so nothing that comes after Stop changes it.
    private func update(_ exchange: UUID, _ change: (inout Exchange) -> Void) {
        for c in conversations.indices {
            guard let e = conversations[c].exchanges.lastIndex(where: { $0.id == exchange }) else { continue }
            guard conversations[c].exchanges[e].status == .answering else { return }
            change(&conversations[c].exchanges[e])
            return
        }
    }

    private func finish(_ exchange: UUID, _ change: (inout Exchange) -> Void) {
        // A stopped or cut answer keeps all that came.
        show(exchange)
        update(exchange) {
            change(&$0)
            // The sources come with the last line, so in a cut answer the `[n]` name nothing.
            // The server saves it the same way.
            if $0.status != .done { $0.text = $0.text.replacing(#/ ?\[\d{1,3}\]/#, with: "") }
        }
        answers.removeValue(forKey: exchange)?.cancel()
        if let id = conversations.first(where: { $0.exchanges.contains { $0.id == exchange } })?.id {
            readUsage(of: id)
        }
    }

    /// The server saves it with the end of the answer, a moment after a Stop, and again when
    /// it has summarized the older messages, which takes it up to 2 minutes.
    private func readUsage(of id: UUID) {
        usageReads[id]?.cancel()
        usageReads[id] = Task {
            for attempt in 0..<65 {
                if let data = try? Data(contentsOf: Self.file(id)),
                   let usage = try? JSONDecoder.chat.decode(Conversation.self, from: data).usage,
                   let index = conversations.firstIndex(where: { $0.id == id }) {
                    if conversations[index].usage != usage { conversations[index].usage = usage }
                    if attempt > 1 && usage.contextTokens <= usage.contextLimit { return }
                } else if attempt > 1 {
                    return
                }
                do { try await Task.sleep(for: .seconds(2)) } catch { return }
            }
        }
    }

    // MARK: - Files

    private static func file(_ id: UUID) -> URL {
        folder.appendingPathComponent("\(id.uuidString).json")
    }
}
