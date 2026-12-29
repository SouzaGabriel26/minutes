import SwiftUI

/// What the lists show of a meeting without opening it: the start of its summary, and who
/// spoke when.
struct Glimpse: Sendable {
    /// One slice of the meeting.
    struct Bar: Sendable {
        /// Who said the most in it, nil when nobody spoke.
        var speaker: String?
        /// How much was said, 0 to 1, against the meeting's busiest slice.
        var level = 0.0
    }

    var tldr: String?
    var bars: [Bar] = []
    /// What the bars span.
    var seconds = 0.0

    static let slices = 120

    init(summary: String?, transcript: String?, duration: TimeInterval?) {
        tldr = summary.flatMap(Self.firstParagraph)
        let turns = transcript.map(Transcript.parse) ?? []
        guard let last = turns.last?.seconds else { return }
        // The audio is gone once there is a transcript, so this is made of its words.
        seconds = max(duration ?? 0, Double(last) + 5)
        var words = Array(repeating: [String: Double](), count: Self.slices)
        for (i, turn) in turns.enumerated() {
            guard let start = turn.seconds else { continue }
            let count = Double(turn.text.split(separator: " ").count)
            // At a common speaking pace, unless someone else speaks before.
            var length = max(1, count / 2.5)
            if i + 1 < turns.count, let next = turns[i + 1].seconds, next > start {
                length = min(length, Double(next - start))
            }
            let first = slice(Double(start)), end = max(first, slice(Double(start) + length))
            for s in first...end { words[s][turn.speaker, default: 0] += count / Double(end - first + 1) }
        }
        let busiest = words.map { $0.values.reduce(0, +) }.max() ?? 0
        guard busiest > 0 else { return }
        bars = words.map { slice in
            Bar(speaker: slice.max { ($0.value, $1.key) < ($1.value, $0.key) }?.key,
                level: slice.values.reduce(0, +) / busiest)
        }
    }

    private func slice(_ second: Double) -> Int {
        guard seconds > 0 else { return 0 }  // Int() crashes on what a division by zero gives
        return min(Self.slices - 1, max(0, Int(second / seconds * Double(Self.slices))))
    }

    /// The text under the first section's heading, which is the TL;DR in any language.
    private static func firstParagraph(_ summary: String) -> String? {
        let lines = summary.components(separatedBy: .newlines).map { $0.trimmingCharacters(in: .whitespaces) }
            .drop { $0.isEmpty || $0.hasPrefix("#") || $0 == "---" }
            .prefix { !$0.isEmpty && !$0.hasPrefix("#") }
        return lines.isEmpty ? nil : lines.joined(separator: " ").replacingOccurrences(of: "**", with: "")
    }
}

/// Reads each meeting's glimpse once, off the main thread, and again when its files change.
@MainActor
final class Glimpses: ObservableObject {
    @Published private var all: [String: Glimpse] = [:]
    private var read: [String: [Date?]] = [:]

    subscript(meeting: Meeting) -> Glimpse? { all[meeting.id] }

    func load(_ meeting: Meeting) async {
        let files = ["summary.md", "transcript.md"].map { meeting.folder.appendingPathComponent($0) }
        let written = files.map {
            (try? FileManager.default.attributesOfItem(atPath: $0.path))?[.modificationDate] as? Date
        }
        guard read[meeting.id] != written else { return }
        read[meeting.id] = written
        let duration = meeting.duration
        all[meeting.id] = await Task.detached(priority: .utility) {
            let texts = files.map { try? String(contentsOf: $0, encoding: .utf8) }
            return Glimpse(summary: texts[0], transcript: texts[1], duration: duration)
        }.value
    }
}

/// Who spoke when, in each voice's color: you above the line, everyone else below it.
struct VoiceStrip: View {
    let bars: [Glimpse.Bar]
    var barWidth: CGFloat = 2.5
    var gap: CGFloat = 2

    var body: some View {
        Canvas { context, size in
            guard !bars.isEmpty else { return }
            let shown = min(bars.count, max(1, Int((size.width + gap) / (barWidth + gap))))
            let step = (size.width - barWidth) / CGFloat(max(1, shown - 1))
            for i in 0..<shown {
                // Narrower than there are slices: each bar is the busiest of the ones it covers.
                let covered = bars[(i * bars.count / shown)..<((i + 1) * bars.count / shown)]
                guard let bar = covered.max(by: { $0.level < $1.level }), let speaker = bar.speaker else { continue }
                let isYou = speaker == "You" || speaker == "Me"
                let half = size.height / 2
                let height = max(barWidth, (half - 1) * CGFloat(bar.level.squareRoot()))
                let rect = CGRect(x: CGFloat(i) * step, y: isYou ? half - 0.5 - height : half + 0.5,
                                  width: barWidth, height: height)
                context.fill(Path(roundedRect: rect, cornerRadius: barWidth / 2),
                             with: .color(Theme.color(forSpeaker: speaker)))
            }
        }
        .accessibilityHidden(true)
    }
}
