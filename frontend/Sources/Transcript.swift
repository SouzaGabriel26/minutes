import Foundation

/// Reads transcript.md (docs/contracts.md, "Meeting files").
enum Transcript {
    struct Turn: Identifiable, Sendable {
        let id: Int
        let time: String
        let speaker: String
        let text: String

        var seconds: Int? { Transcript.seconds(time) }
    }

    /// Of "HH:MM:SS".
    static func seconds(_ time: String) -> Int? {
        let parts = time.split(separator: ":").compactMap { Int($0) }
        return parts.count == 3 ? (parts[0] * 60 + parts[1]) * 60 + parts[2] : nil
    }

    /// Lines look like: **[00:01:44] You:** text, or **[00:01:50] Them (Speaker 2):** text
    static func parse(_ markdown: String) -> [Turn] {
        var turns: [Turn] = []
        for line in markdown.components(separatedBy: .newlines) where line.hasPrefix("**[") {
            guard let close = line.range(of: "]"), let end = line.range(of: ":** ") else { continue }
            let time = String(line[line.index(line.startIndex, offsetBy: 3)..<close.lowerBound])
            let speaker = line[close.upperBound..<end.lowerBound].trimmingCharacters(in: .whitespaces)
            turns.append(Turn(id: turns.count, time: time, speaker: speaker, text: String(line[end.upperBound...])))
        }
        return turns
    }

    /// The id of the last turn that starts at `ms` or before it, or of the first turn.
    static func turn(at ms: Int, in turns: [Turn]) -> Int? {
        let started = turns.last { turn in turn.seconds.map { $0 * 1000 <= ms } ?? false }
        return (started ?? turns.first)?.id
    }

    /// The speaker labels, in order of first appearance.
    static func speakers(_ turns: [Turn]) -> [String] {
        var seen: [String] = []
        for turn in turns where !seen.contains(turn.speaker) { seen.append(turn.speaker) }
        return seen
    }
}
