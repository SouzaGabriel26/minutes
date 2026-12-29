import SwiftUI

/// Renders the Markdown Claude writes (headings, bullets, task lists, numbered
/// lists, paragraphs). SwiftUI's built-in Markdown only handles inline styles,
/// so blocks are parsed here and inline styles are left to AttributedString.
struct MarkdownView: View {
    let markdown: String
    /// The `[n]` in the text that are links, opened with `link(to:)`.
    var citations: [Int] = []

    static func link(to citation: Int) -> URL { URL(string: "minutes-citation:\(citation)")! }

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            ForEach(Array(Self.parse(markdown).enumerated()), id: \.offset) { _, block in
                view(for: block)
            }
        }
        .textSelection(.enabled)
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    enum Block {
        case heading(level: Int, text: String)
        case bullet(indent: Int, text: String)
        case task(done: Bool, text: String)
        case numbered(number: String, text: String)
        case paragraph(String)
        case rule
    }

    @ViewBuilder
    private func view(for block: Block) -> some View {
        switch block {
        case .heading(let level, let text):
            Text(inline(text))
                .font(level == 1 ? .title.bold() : level == 2 ? .title3.bold() : .headline)
                .padding(.top, level == 1 ? 0 : 10)
        case .bullet(let indent, let text):
            HStack(alignment: .firstTextBaseline, spacing: 6) {
                Text(indent == 0 ? "•" : "◦").foregroundStyle(.secondary)
                Text(inline(text))
            }
            .padding(.leading, CGFloat(indent) * 18)
        case .task(let done, let text):
            HStack(alignment: .firstTextBaseline, spacing: 6) {
                Image(systemName: done ? "checkmark.square" : "square").foregroundStyle(.secondary)
                Text(inline(text))
            }
        case .numbered(let number, let text):
            HStack(alignment: .firstTextBaseline, spacing: 6) {
                Text("\(number).").foregroundStyle(.secondary).monospacedDigit()
                Text(inline(text))
            }
        case .paragraph(let text):
            Text(inline(text))
        case .rule:
            Divider()
        }
    }

    private func inline(_ text: String) -> AttributedString {
        let options = AttributedString.MarkdownParsingOptions(interpretedSyntax: .inlineOnlyPreservingWhitespace)
        var result = (try? AttributedString(markdown: text, options: options)) ?? AttributedString(text)
        for citation in citations {
            var rest = result.startIndex
            while let range = result[rest...].range(of: "[\(citation)]") {
                result[range].link = Self.link(to: citation)
                rest = range.upperBound
            }
        }
        return result
    }

    static func parse(_ markdown: String) -> [Block] {
        var blocks: [Block] = []
        var paragraph: [String] = []

        func flushParagraph() {
            if !paragraph.isEmpty {
                blocks.append(.paragraph(paragraph.joined(separator: " ")))
                paragraph = []
            }
        }

        for rawLine in markdown.components(separatedBy: .newlines) {
            let indent = rawLine.prefix { $0 == " " }.count / 2
            let line = rawLine.trimmingCharacters(in: .whitespaces)
            if line.isEmpty {
                flushParagraph()
                continue
            }
            if let hashes = line.firstIndex(where: { $0 != "#" }), line.hasPrefix("#"), line[hashes] == " " {
                flushParagraph()
                let level = line.distance(from: line.startIndex, to: hashes)
                blocks.append(.heading(level: level, text: String(line[hashes...]).trimmingCharacters(in: .whitespaces)))
            } else if line.hasPrefix("- [ ] ") || line.lowercased().hasPrefix("- [x] ") {
                flushParagraph()
                blocks.append(.task(done: !line.hasPrefix("- [ ] "), text: String(line.dropFirst(6))))
            } else if line.hasPrefix("- ") || line.hasPrefix("* ") {
                flushParagraph()
                blocks.append(.bullet(indent: indent, text: String(line.dropFirst(2))))
            } else if let number = numberedPrefix(line) {
                flushParagraph()
                blocks.append(.numbered(number: number,
                                        text: String(line.dropFirst(number.count + 1)).trimmingCharacters(in: .whitespaces)))
            } else if line == "---" || line == "***" {
                flushParagraph()
                blocks.append(.rule)
            } else {
                paragraph.append(line)
            }
        }
        flushParagraph()
        return blocks
    }

    /// "12" for "12. Something", nil otherwise.
    private static func numberedPrefix(_ line: String) -> String? {
        let digits = line.prefix { $0.isNumber }
        guard !digits.isEmpty, line.dropFirst(digits.count).hasPrefix(". ") else { return nil }
        return String(digits)
    }
}
