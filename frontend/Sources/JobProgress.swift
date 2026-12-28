import SwiftUI

/// Where a job is, from its STATUS line (docs/contracts.md, "Jobs").
struct JobStep {
    /// The steps a person cares about, with the start of the lines that belong to each.
    /// A line that matches none is shown as it is.
    private static let transcribing: [(name: String, lines: [String])] = [
        ("Cleaning up the audio", ["Converting audio", "Removing speaker echo"]),
        ("Finding speech", ["Finding speech", "Detecting language"]),
        ("Transcribing", ["Transcribing"]),
        ("Telling voices apart", ["Separating voices", "Checking voices"]),
        ("Writing the transcript", ["Merging transcript", "Deleting audio"]),
    ]
    private static let summarizing: [(name: String, lines: [String])] = [
        ("Writing the summary", ["Summarizing"]),
        ("Getting it ready for questions", ["Finding the meeting type", "Indexing meetings"]),
    ]

    let names: [String]
    /// The one running.
    let index: Int

    init?(status: String) {
        for steps in [Self.transcribing, Self.summarizing] {
            if let index = steps.firstIndex(where: { $0.lines.contains { status.hasPrefix($0) } }) {
                names = steps.map(\.name)
                self.index = index
                return
            }
        }
        return nil
    }

    /// Of the "(3/12)" some lines count with.
    static func fraction(of status: String) -> Double? {
        guard let match = status.firstMatch(of: #/\((\d+)/(\d+)\)/#),
              let done = Double(match.1), let total = Double(match.2), total > 0 else { return nil }
        return min(max((done - 1) / total, 0), 1)
    }

    /// Of the whole job: the steps before this one, and what this one counted.
    func progress(_ status: String) -> Double {
        (Double(index) + (Self.fraction(of: status) ?? 0)) / Double(names.count)
    }
}

/// A job's status on one line.
struct JobProgress: View {
    let label: String

    var body: some View {
        HStack(spacing: 8) {
            ProgressRing(fraction: JobStep.fraction(of: label))
            Text(label)
                .font(.callout)
                .foregroundStyle(.secondary)
                .lineLimit(1)
        }
    }
}

/// The page of a meeting while its first transcript or summary is being made.
struct WorkingView: View {
    let status: String
    let duration: TimeInterval?

    var body: some View {
        let step = JobStep(status: status)
        VStack(alignment: .leading, spacing: 0) {
            Text(title).font(.sectionTitle)
            Text(step?.index == nil || step?.names.count == 5
                ? "The transcript is made on this Mac. You can close the window and keep working."
                : "Claude writes it from the transcript, around your notes.")
                .foregroundStyle(.secondary)
                .padding(.top, 4)
            VStack(alignment: .leading, spacing: 12) {
                if let step {
                    ForEach(Array(step.names.enumerated()), id: \.offset) { i, name in
                        row(name, i < step.index ? .done : i == step.index ? .running : .waiting)
                    }
                } else {
                    row(status, .running)
                }
            }
            .padding(.top, 24)
            .motion(Motion.swap, value: step?.index)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(.top, 36)
    }

    private var title: String {
        duration.map { "Turning \(formatDuration($0)) into notes" } ?? "Turning the meeting into notes"
    }

    private enum State { case done, running, waiting }

    private func row(_ name: String, _ state: State) -> some View {
        HStack(spacing: 11) {
            Group {
                switch state {
                case .done: Image(systemName: "checkmark").font(.system(size: 12, weight: .semibold)).foregroundStyle(Theme.success)
                case .running: ProgressRing(fraction: JobStep.fraction(of: status))
                case .waiting: Circle().fill(Theme.fillStrong).frame(width: 6, height: 6)
                }
            }
            .frame(width: 18, height: 18)
            Text(name)
                .font(.reading.weight(state == .running ? .semibold : .regular))
                .foregroundStyle(state == .waiting ? .secondary : .primary)
        }
        .accessibilityElement(children: .combine)
        .accessibilityValue(state == .done ? "Done" : state == .running ? "In progress" : "Waiting")
    }
}
