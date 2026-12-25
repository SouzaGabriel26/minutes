import Foundation

/// The chat's data: what `minutes serve` sends (docs/contracts.md, "Chat"), and the
/// conversations saved in the recordings folder. Keys are snake_case in both.

/// Something an answer cites: a moment of a meeting, or the meeting as a whole.
struct ChatSource: Codable, Hashable, Identifiable {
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
struct Exchange: Codable, Identifiable {
    enum Status: String, Codable {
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
}

struct Conversation: Codable, Identifiable {
    var schemaVersion = 1
    var id = UUID()
    var exchanges: [Exchange]

    var title: String { exchanges.first?.question ?? "" }
    var lastAskedAt: Date { exchanges.last?.askedAt ?? .distantPast }
    var isAnswering: Bool { exchanges.last?.status == .answering }
}

/// The body of `POST /ask`.
struct ChatRequest: Encodable {
    struct Moment: Encodable {
        let meetingId: String
        let startMs: Int?
    }

    struct Turn: Encodable {
        let role: String
        let text: String
        var sources: [Moment] = []
    }

    let question: String
    let history: [Turn]

    /// `earlier` is the conversation so far. A question that got no answer is left out.
    init(question: String, earlier: [Exchange]) {
        self.question = question
        history = earlier.filter { !$0.text.isEmpty }.flatMap { exchange in
            [Turn(role: "user", text: exchange.question),
             Turn(role: "assistant", text: exchange.text,
                  sources: exchange.sources.map { Moment(meetingId: $0.meetingId, startMs: $0.startMs) })]
        }
    }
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
        encoder.dateEncodingStrategy = .iso8601
        encoder.outputFormatting = [.prettyPrinted, .sortedKeys]
        return encoder
    }
}
