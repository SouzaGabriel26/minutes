import SwiftUI

/// Renders the Markdown Claude writes (headings, bullets, task lists, numbered
/// lists, paragraphs). SwiftUI's built-in Markdown only handles inline styles,
/// so blocks are parsed here and inline styles are left to AttributedString.
struct MarkdownView: View {
    let markdown: String
    /// The `[n]` in the text that are links, opened with `link(to:)`.
    var citations: [Int] = []

    static func link(to citation: Int) -> URL { URL(string: "minutes-citation:\(citation)")! }

    var body: some View { MarkdownBlocks(blocks: Self.parse(markdown), citations: citations) }

    enum Block {
        case heading(level: Int, text: String)
        case bullet(indent: Int, text: String)
        case task(done: Bool, text: String)
        case numbered(number: String, text: String)
        case paragraph(String)
        case rule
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

    /// Bold, italics and code. A link keeps only its text: these texts come from what people
    /// said in meetings, which must not be able to send the user anywhere. The app's own links,
    /// the citations, are added later.
    static func inline(_ text: String) -> AttributedString {
        let options = AttributedString.MarkdownParsingOptions(interpretedSyntax: .inlineOnlyPreservingWhitespace)
        var result = (try? AttributedString(markdown: text, options: options)) ?? AttributedString(text)
        result.link = nil
        return result
    }

    /// "12" for "12. Something", nil otherwise.
    private static func numberedPrefix(_ line: String) -> String? {
        let digits = line.prefix { $0.isNumber }
        guard !digits.isEmpty, line.dropFirst(digits.count).hasPrefix(". ") else { return nil }
        return String(digits)
    }
}

/// Parsed blocks, set for reading.
struct MarkdownBlocks: View {
    let blocks: [MarkdownView.Block]
    var citations: [Int] = []

    var body: some View {
        VStack(alignment: .leading, spacing: 9) {
            ForEach(Array(blocks.enumerated()), id: \.offset) { _, block in
                view(for: block)
            }
        }
        .font(.reading)
        .lineSpacing(4)
        .textSelection(.enabled)
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    @ViewBuilder
    private func view(for block: MarkdownView.Block) -> some View {
        switch block {
        case .heading(let level, let text):
            words(text)
                .font(level == 1 ? .system(size: 20, weight: .bold) : level == 2 ? .sectionTitle : .rowTitle)
                .padding(.top, level == 1 ? 0 : level == 2 ? 20 : 8)
                .accessibilityAddTraits(.isHeader)
        case .bullet(let indent, let text):
            HStack(alignment: .firstTextBaseline, spacing: 9) {
                Text(indent == 0 ? "•" : "◦").foregroundStyle(.secondary)
                words(text)
            }
            .padding(.leading, CGFloat(indent) * 18)
        case .task(let done, let text):
            HStack(alignment: .firstTextBaseline, spacing: 9) {
                Image(systemName: done ? "checkmark.circle.fill" : "circle").foregroundStyle(.secondary)
                words(text)
            }
        case .numbered(let number, let text):
            HStack(alignment: .firstTextBaseline, spacing: 9) {
                Text("\(number).").foregroundStyle(.secondary).monospacedDigit()
                words(text)
            }
        case .paragraph(let text):
            words(text)
        case .rule:
            Divider()
        }
    }

    @ViewBuilder
    private func words(_ text: String) -> some View {
        let text = cited(text)
        if text.runs.contains(where: { $0.link != nil }) {
            CitedText(text: text)
        } else {
            Text(text)
        }
    }

    private func cited(_ text: String) -> AttributedString {
        var result = MarkdownView.inline(text)
        for citation in citations {
            var rest = result.startIndex
            while let range = result[rest...].range(of: "[\(citation)]") {
                result[range].link = MarkdownView.link(to: citation)
                result[range].font = .system(size: 12, weight: .semibold)
                result[range].foregroundColor = Theme.accent
                result[range].backgroundColor = Theme.selection  // like the number on its source
                rest = range.upperBound
            }
        }
        return result
    }
}

/// A text whose links look like something to click: the pointing hand and a highlight under
/// the pointer. Text that can be selected shows the text cursor over its links too, and a
/// link has no view to change it on, so a clear one is laid over each.
private struct CitedText: View {
    let text: AttributedString

    var body: some View {
        #if compiler(>=6.0)  // the first Command Line Tools with the macOS 15 SDK
        if #available(macOS 15, *) {
            marked.overlayPreferenceValue(Text.LayoutKey.self) { layouts in
                GeometryReader { space in
                    ForEach(LinkArea.all(in: layouts, space)) { LinkOverlay(area: $0) }
                }
            }
        } else {
            Text(text)
        }
        #else
        Text(text)
        #endif
    }

    #if compiler(>=6.0)
    /// The same text, with each link's address readable from its layout.
    @available(macOS 15, *)
    private var marked: Text {
        text.runs[\.link].reduce(Text(verbatim: "")) { text, run in
            let piece = Text(AttributedString(self.text[run.1]))
            guard let link = run.0 else { return text + piece }
            return text + piece.customAttribute(LinkMark(url: link))
        }
    }
    #endif
}

#if compiler(>=6.0)
@available(macOS 15, *)
private struct LinkMark: TextAttribute {
    let url: URL
}

/// Where a link was drawn.
@available(macOS 15, *)
private struct LinkArea: Identifiable {
    let id: Int
    let url: URL
    let rect: CGRect

    static func all(in layouts: Text.LayoutKey.Value, _ space: GeometryProxy) -> [LinkArea] {
        var areas: [LinkArea] = []
        for anchored in layouts {
            let origin = space[anchored.origin]
            for line in anchored.layout {
                for run in line {
                    guard let mark = run[LinkMark.self] else { continue }
                    let rect = run.typographicBounds.rect.offsetBy(dx: origin.x, dy: origin.y)
                    if let last = areas.last, last.url == mark.url, abs(last.rect.midY - rect.midY) < 2,
                       rect.minX - last.rect.maxX < 1 {
                        // "[", "3" and "]" can be drawn apart.
                        areas[areas.count - 1] = LinkArea(id: last.id, url: last.url, rect: last.rect.union(rect))
                    } else {
                        areas.append(LinkArea(id: areas.count, url: mark.url, rect: rect))
                    }
                }
            }
        }
        return areas
    }
}

@available(macOS 15, *)
private struct LinkOverlay: View {
    @Environment(\.openURL) private var openURL
    let area: LinkArea

    var body: some View {
        HoverReader { isOver in
            RoundedRectangle(cornerRadius: 3)
                .fill(Color.primary.opacity(isOver ? 0.1 : 0))
                .contentShape(Rectangle())
        }
        .pointerStyle(.link)
        .onTapGesture { openURL(area.url) }
        .frame(width: area.rect.width, height: area.rect.height)
        .offset(x: area.rect.minX, y: area.rect.minY)
        .accessibilityHidden(true)  // the text's own link is still there for VoiceOver
    }
}
#endif
