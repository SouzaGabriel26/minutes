import SwiftUI

/// summary.md, laid out for a quick read: what it was about, what is left to do, then the
/// rest in the order it was written. Text it doesn't recognize is shown as plain Markdown.
struct SummaryView: View {
    let markdown: String
    /// The meeting's own, on the page already.
    let title: String
    /// A name or label → its transcript label, for its color.
    let speakers: [String: String]
    /// The due dates it has, when they are known.
    let dues: Set<String>?

    private struct Section {
        var heading: MarkdownView.Block?
        var blocks: [MarkdownView.Block] = []

        var isTLDR: Bool {
            guard case .heading(_, let text)? = heading else { return true }  // text before any heading
            return text.uppercased() == "TL;DR"
        }

        var hasTasks: Bool {
            blocks.contains { if case .task = $0 { true } else { false } }
        }
    }

    var body: some View {
        let (name, sections) = Self.split(markdown)
        let lead = sections.first
        let rest = sections.dropFirst()
        VStack(alignment: .leading, spacing: 30) {
            VStack(alignment: .leading, spacing: 10) {
                if let name, name != title { Text(name).font(.sectionTitle) }
                if let lead { leadView(lead) }
            }
            ForEach(Array((rest.filter(\.hasTasks) + rest.filter { !$0.hasTasks }).enumerated()), id: \.offset) { _, section in
                if section.hasTasks {
                    tasks(section)
                } else {
                    MarkdownBlocks(blocks: [section.heading].compactMap { $0 } + section.blocks)
                }
            }
        }
        .textSelection(.enabled)
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    /// The TL;DR needs no heading: it is the first thing on the page, in larger type. Its
    /// heading is the same in every language.
    @ViewBuilder
    private func leadView(_ section: Section) -> some View {
        if section.isTLDR, section.blocks.allSatisfy({ if case .paragraph = $0 { true } else { false } }) {
            ForEach(Array(section.blocks.enumerated()), id: \.offset) { _, block in
                if case .paragraph(let text) = block {
                    Text(MarkdownView.inline(text)).font(.lead).lineSpacing(6)
                }
            }
        } else {
            MarkdownBlocks(blocks: [section.heading].compactMap { $0 } + section.blocks)
        }
    }

    private func tasks(_ section: Section) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            if case .heading(_, let text) = section.heading {
                Text(MarkdownView.inline(text)).font(.sectionTitle).padding(.bottom, 6)
                    .accessibilityAddTraits(.isHeader)
            }
            ForEach(Array(section.blocks.enumerated()), id: \.offset) { _, block in
                if case .task(let done, let text) = block {
                    task(done, text)
                } else {
                    MarkdownBlocks(blocks: [block])
                }
            }
        }
    }

    private func task(_ done: Bool, _ text: String) -> some View {
        let task = ActionItem(text, dues: dues)
        return HStack(alignment: .firstTextBaseline, spacing: 10) {
            Image(systemName: done ? "checkmark.circle.fill" : "circle")
                .foregroundStyle(.secondary)
                .accessibilityLabel(done ? "Done" : "To do")
            Group {
                if let owner = task.owner {
                    Text(owner == "Me" ? "You" : owner).fontWeight(.semibold)
                        .foregroundStyle(speakers[owner].map(Theme.color(forSpeaker:)) ?? .primary)
                        + Text("  ") + Text(MarkdownView.inline(task.text))
                } else {
                    Text(MarkdownView.inline(task.text))
                }
            }
            .font(.reading)
            .lineSpacing(3)
            .frame(maxWidth: .infinity, alignment: .leading)
            if let due = task.due {
                Text(due).font(.detail).foregroundStyle(.secondary)
                    .frame(maxWidth: 150, alignment: .trailing)
                    .multilineTextAlignment(.trailing)
            }
        }
        .padding(.vertical, 5)
    }

    /// "Nina — Write the copy (Friday)", as `minutes summarize` renders an action item.
    private struct ActionItem {
        var owner: String?
        var text: String
        var due: String?

        init(_ line: String, dues: Set<String>?) {
            text = line
            if let dash = line.range(of: " — "), line.distance(from: line.startIndex, to: dash.lowerBound) <= 50 {
                owner = String(line[..<dash.lowerBound]).replacingOccurrences(of: "**", with: "")
                text = String(line[dash.upperBound...])
            }
            if let match = text.firstMatch(of: #/ \(([^()]{1,40})\)$/#), dues?.contains(String(match.1)) ?? true {
                due = String(match.1)
                text = String(text[..<match.range.lowerBound])
            }
        }
    }

    private static func split(_ markdown: String) -> (title: String?, sections: [Section]) {
        var title: String?
        var sections: [Section] = []
        for block in MarkdownView.parse(markdown) {
            switch block {
            case .heading(1, let text) where title == nil && sections.isEmpty:
                title = text
            case .heading(1, _), .heading(2, _):
                sections.append(Section(heading: block))
            default:
                if sections.isEmpty { sections.append(Section()) }
                sections[sections.count - 1].blocks.append(block)
            }
        }
        return (title, sections)
    }
}
