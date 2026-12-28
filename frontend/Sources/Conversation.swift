import Foundation

/// The chat's data: what `minutes serve` sends (docs/contracts.md, "Chat"), and the
/// conversations saved in the recordings folder. Keys are snake_case in both.

/// Something an answer cites: a moment of a meeting, or the meeting as a whole.
struct ChatSource: Decodable, Hashable, Identifiable {
    let number: Int
    let meetingId: String  // the meeting's folder name
    let title: String
    let state: String
    let kind: String?
    let startMs: Int?
    let text: String
    var id: Int { number }
}

/// One line of the answer's stream.
enum ChatEvent {
    case step(String)
    case text(String)
    case answer(outcome: String, text: String, sources: [ChatSource])
    case error(String, noIndex: Bool)

    private struct Line: Decodable {
        let type: String
        let label: String?
        let text: String?
        let outcome: String?
        let sources: [ChatSource]?
        let message: String?
        let noIndex: Bool?
    }

    /// nil for a line this version doesn't know.
    init?(line: Data) {
        guard let line = try? JSONDecoder.chat.decode(Line.self, from: line) else { return nil }
        switch line.type {
        case "step": self = .step(line.label ?? "")
        case "text": self = .text(line.text ?? "")
        case "answer":
            self = .answer(outcome: line.outcome ?? "", text: line.text ?? "", sources: line.sources ?? [])
        case "error": self = .error(line.message ?? "", noIndex: line.noIndex ?? false)
        default: return nil
        }
    }
}

/// A question and its answer.
struct Exchange: Decodable, Identifiable {
    enum Status: String, Decodable {
        case answering, done, stopped, failed
    }

    var id = UUID()
    let question: String
    var askedAt = Date()
    var status = Status.answering
    /// What the agent did, in words for the user.
    var steps: [String] = []
    var text = ""
    /// `answered`, `not_found` or `refused`, once it is done.
    var outcome: String?
    var sources: [ChatSource] = []
    var error: String?
    /// It failed because the meetings are not in a search index yet.
    var noIndex: Bool?
    /// The ones it was asked again in place of. Only in memory: it is not in the file.
    var replaces: [UUID]?
}

/// How full a conversation is, and what it cost. The server counts both.
struct ChatUsage: Decodable, Equatable {
    /// What the next question sends of the conversation, and where the older part of it is
    /// summarized for Claude.
    let contextTokens: Int
    let contextLimit: Int
    /// By every call made for it.
    let spentTokens: Int
}

struct Conversation: Decodable, Identifiable {
    var schemaVersion = 1
    var id = UUID()
    var exchanges: [Exchange]
    /// The folder name of the meeting whose chat this is. nil for the home chat, which reads
    /// every meeting.
    var meetingId: String?
    /// nil until an answer ends.
    var usage: ChatUsage?

    var title: String { exchanges.first?.question ?? "" }
    var lastAskedAt: Date { exchanges.last?.askedAt ?? .distantPast }
    var isAnswering: Bool { exchanges.last?.status == .answering }
}

/// The body of `POST /ask`. What was said before is with the server, by conversation.
struct ChatRequest: Encodable {
    let conversationId: UUID
    let exchangeId: UUID
    let question: String
    /// Left out for the home chat. With it, the server reads no other meeting.
    let meetingId: String?
    let replaces: [UUID]
}

extension JSONDecoder {
    static var chat: JSONDecoder {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        decoder.dateDecodingStrategy = .iso8601
        return decoder
    }
}

extension JSONEncoder {
    static var chat: JSONEncoder {
        let encoder = JSONEncoder()
        encoder.keyEncodingStrategy = .convertToSnakeCase
        return encoder
    }
}
