import SwiftUI

final class ChatViewState: ObservableObject {
    @Published var deleting: Conversation?
}

/// The field a question is typed in, on the home screen and under a conversation.
struct AskBar: View {
    @Binding var text: String
    let prompt: String
    /// Set while an answer is being written: the button stops it.
    var onStop: (() -> Void)?
    /// It came with a question to send.
    var startsFocused = false
    /// Asks what is typed. False when nothing was asked: it is empty, or an answer is being written.
    let onAsk: () -> Bool
    @FocusState private var isFocused: Bool

    private var isEmpty: Bool { text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty }

    var body: some View {
        HStack(alignment: .bottom, spacing: 8) {
            TextField(prompt, text: $text, axis: .vertical)
                .lineLimit(1...5)
                .textFieldStyle(.plain)
                .focused($isFocused)
                .onSubmit(ask)
                .onAppear {
                    guard startsFocused else { return }
                    DispatchQueue.main.async {
                        isFocused = true
                        moveToEnd()
                    }
                }
            if let onStop {
                Button(action: onStop) {
                    Image(systemName: "stop.circle.fill").font(.title2)
                }
                .buttonStyle(.plain)
                .foregroundStyle(Theme.accent)
                // No Esc: it also closes a suggestion or the accents menu while typing.
                .help("Stop answering")
            } else {
                Button(action: ask) {
                    Image(systemName: "arrow.up.circle.fill").font(.title2)
                }
                .buttonStyle(.plain)
                .foregroundStyle(isEmpty ? AnyShapeStyle(.tertiary) : AnyShapeStyle(Theme.accent))
                .disabled(isEmpty)
                .help("Ask (Enter)")
            }
        }
        .padding(.horizontal, 12)
        .padding(.vertical, 8)
        .background(.background, in: RoundedRectangle(cornerRadius: 10))
        .overlay(RoundedRectangle(cornerRadius: 10).strokeBorder(.quaternary))
    }

    private func ask() {
        // `onStop` can't decide this: the field may still hold the `ask` of an earlier update,
        // from when the answer was being written.
        if onAsk() { return }
        moveToEnd()
    }

    /// Enter and focus select the whole field, so the next letter would erase what is there.
    private func moveToEnd() {
        DispatchQueue.main.async {
            (NSApp.keyWindow?.firstResponder as? NSTextView)?.moveToEndOfDocument(nil)
        }
    }
}

/// Under the question field: how much of the conversation Claude reads, and what it spent.
struct UsageLine: View {
    let usage: ChatUsage

    var body: some View {
        // Next to a meeting there is no room for the bar.
        ViewThatFits(in: .horizontal) {
            line(hasBar: true)
            line(hasBar: false)
        }
        .font(.caption)
        .monospacedDigit()
        .foregroundStyle(.secondary)
    }

    private func line(hasBar: Bool) -> some View {
        HStack(spacing: 8) {
            if hasBar {
                ProgressView(value: Double(min(usage.contextTokens, usage.contextLimit)), total: Double(usage.contextLimit))
                    .progressViewStyle(.linear)
                    .controlSize(.mini)
                    .frame(width: 70)
            }
            Text("Context \(Self.short(usage.contextTokens)) of \(Self.short(usage.contextLimit)) tokens")
                .help("About how much of this chat goes to Claude with your next question. Past \(Self.short(usage.contextLimit)), older messages are summarized for Claude, all but the last 3 questions and answers. You still see everything.")
            Spacer()
            Text("\(Self.short(usage.spentTokens)) tokens used")
                .help("Everything Claude read and wrote for this chat, searches included, as Claude Code counts it: \(usage.spentTokens.formatted()) tokens. Answers that were stopped or failed count only in part.")
        }
        .lineLimit(1)
    }

    /// "4.1K"
    private static func short(_ tokens: Int) -> String {
        tokens.formatted(.number.notation(.compactName).precision(.significantDigits(1...3)).locale(Locale(identifier: "en_US")))
    }
}

/// The open conversation with every meeting, or the list of all of them.
struct ChatsView: View {
    @EnvironmentObject private var chats: ChatStore
    @EnvironmentObject private var preferences: Preferences
    @ObservedObject var ui: ViewState
    @StateObject private var state = ChatViewState()

    private var open: Conversation? { chats.conversations.first { $0.id == ui.conversation } }

    var body: some View {
        VStack(spacing: 0) {
            if let open {
                header(open)
                Divider()
                ConversationView(conversation: open, ui: ui)
                    .id(open.id)
            } else {
                list
            }
            AskBar(text: $ui.followUp, prompt: open == nil ? "Ask anything about your meetings" : "Ask a follow-up",
                   onStop: open.flatMap { open in open.isAnswering ? { chats.stop(open.id) } : nil },
                   startsFocused: !ui.followUp.isEmpty) {
                guard let id = chats.ask(ui.followUp, in: open?.id) else { return false }
                ui.conversation = id
                ui.followUp = ""
                return true
            }
            .frame(maxWidth: 820)
            .padding([.horizontal, .top], 12)
            .padding(.bottom, open == nil ? 12 : 6)
            if let open {
                // Its place is kept until the first answer ends, or the field would jump then.
                UsageLine(usage: open.usage ?? ChatUsage(contextTokens: 0, contextLimit: 1, spentTokens: 0))
                    .opacity(open.usage == nil ? 0 : 1)
                    .accessibilityHidden(open.usage == nil)
                    .allowsHitTesting(open.usage != nil)
                    .padding(.horizontal, 12)  // under the field's text
                    .frame(maxWidth: 820)
                    .padding(.horizontal, 12)
                    .padding(.bottom, 10)
            }
        }
        .navigationTitle(preferences.discreet ? "Minutes" : open?.title ?? "Chats")
        .confirmationDialog("Delete this chat?", isPresented: isDeleting, presenting: state.deleting) { chat in
            Button("Delete", role: .destructive) {
                chats.delete(chat.id)
                if ui.conversation == chat.id { ui.conversation = nil }
            }
        } message: { chat in
            Text("“\(chat.title.prefix(80))” can't be recovered. The meetings are not touched.")
        }
    }

    private var isDeleting: Binding<Bool> {
        Binding(get: { state.deleting != nil }, set: { if !$0 { state.deleting = nil } })
    }

    private func header(_ open: Conversation) -> some View {
        HStack(spacing: 12) {
            Button {
                ui.conversation = nil
            } label: {
                Label("Chats", systemImage: "chevron.left")
            }
            .help("All chats")
            Text(open.title).font(.headline).lineLimit(1)
            Spacer()
            Button {
                state.deleting = open
            } label: {
                Image(systemName: "trash")
            }
            .help("Delete this chat")
        }
        .buttonStyle(.borderless)
        .padding(.horizontal, 20)
        .padding(.vertical, 12)
    }

    @ViewBuilder
    private var list: some View {
        if chats.home.isEmpty {
            EmptyState(symbol: "bubble.left.and.bubble.right", title: "No chats yet",
                       message: "Ask what was decided, who said what or what is left to do. Answers come from your summarized meetings, and show where each thing was said.")
                .frame(maxHeight: .infinity)
        } else {
            List(chats.home) { chat in
                Button {
                    ui.conversation = chat.id
                } label: {
                    HStack {
                        VStack(alignment: .leading, spacing: 2) {
                            Text(chat.title).lineLimit(1)
                            Text(chat.lastAskedAt.formatted(date: .abbreviated, time: .shortened))
                                .font(.caption)
                                .foregroundStyle(.secondary)
                        }
                        Spacer()
                        if chat.isAnswering { ProgressView().controlSize(.small) }
                    }
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .padding(.vertical, 4)
                .contextMenu {
                    Button("Delete…", role: .destructive) { state.deleting = chat }
                }
            }
            .scrollContentBackground(.hidden)
        }
    }
}

struct ConversationView: View {
    @EnvironmentObject private var chats: ChatStore
    let conversation: Conversation
    @ObservedObject var ui: ViewState

    /// Next to a meeting, where there is less room and no need to name it.
    private var isInMeeting: Bool { conversation.meetingId != nil }

    var body: some View {
        GeometryReader { geometry in
            ScrollViewReader { proxy in
                ScrollView {
                    VStack(alignment: .leading, spacing: 28) {
                        ForEach(conversation.exchanges) { exchange in
                            let isLast = exchange.id == conversation.exchanges.last?.id
                            ExchangeView(exchange: exchange, ui: ui, isInMeeting: isInMeeting,
                                         onAskAgain: isLast ? { chats.askAgain(in: conversation.id) } : nil)
                                // Tall enough for a new question to go to the top, with
                                // its answer growing under it instead of moving the text.
                                .frame(minHeight: isLast ? max(0, geometry.size.height - 44) : nil, alignment: .top)
                        }
                    }
                    .padding(.horizontal, isInMeeting ? 16 : 28)
                    .padding(.vertical, 22)
                    .frame(maxWidth: 820)
                    .frame(maxWidth: .infinity)
                }
                .onAppear { show(conversation.exchanges.last, proxy) }
                .onChange(of: conversation.exchanges.last?.id) { show(conversation.exchanges.last, proxy) }
            }
        }
    }

    private func show(_ exchange: Exchange?, _ proxy: ScrollViewProxy) {
        guard let exchange, conversation.exchanges.count > 1 else { return }
        // Once it is laid out.
        DispatchQueue.main.async { proxy.scrollTo(exchange.id, anchor: .top) }
    }
}

/// A question, what the agent did, the answer and what it cites.
struct ExchangeView: View {
    @EnvironmentObject private var store: MeetingStore
    let exchange: Exchange
    @ObservedObject var ui: ViewState
    /// It was asked in a meeting's chat.
    let isInMeeting: Bool
    /// Only the last question can be asked again.
    let onAskAgain: (() -> Void)?

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            Text(exchange.question)
                .textSelection(.enabled)
                .padding(.horizontal, 12)
                .padding(.vertical, 8)
                .background(Theme.accent.opacity(0.14), in: RoundedRectangle(cornerRadius: 12))
                .frame(maxWidth: .infinity, alignment: .trailing)
                .padding(.leading, isInMeeting ? 24 : 60)
            steps
            if !exchange.text.isEmpty {
                MarkdownView(markdown: exchange.text, citations: exchange.sources.map(\.number))
                    .lineSpacing(3)
                    .environment(\.openURL, OpenURLAction { url in
                        // Only our own links: the text comes from what people said in
                        // meetings, which must not be able to send the user anywhere.
                        if let source = exchange.sources.first(where: { MarkdownView.link(to: $0.number) == url }) {
                            open(source)
                        }
                        return .handled
                    })
            }
            ending
            if !exchange.sources.isEmpty { sources }
            ForEach(unread) { meeting in
                UnreadMeeting(meeting: meeting, askedAt: exchange.askedAt, wasNotIndexed: isNotIndexed(meeting),
                              isInMeeting: isInMeeting, onAskAgain: onAskAgain)
            }
            // Not when the meeting could not be read: it may hold the answer.
            if isInMeeting && exchange.outcome == "not_found"
                && !exchange.sources.contains(where: { $0.state != "searchable" }) { homeChatLink }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    @ViewBuilder
    private var steps: some View {
        if exchange.status == .answering && exchange.text.isEmpty {
            VStack(alignment: .leading, spacing: 6) {
                stepList(exchange.steps)
                HStack(spacing: 8) {
                    ProgressView().controlSize(.small)
                    Text(exchange.steps.isEmpty ? "Thinking…" : "Working on it…")
                }
            }
            .font(.callout)
            .foregroundStyle(.secondary)
        } else if !exchange.steps.isEmpty {
            DisclosureGroup(exchange.steps.count == 1 ? "1 step" : "\(exchange.steps.count) steps") {
                VStack(alignment: .leading, spacing: 6) { stepList(exchange.steps) }
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(.top, 4)
            }
            .font(.callout)
            .foregroundStyle(.secondary)
        }
    }

    private func stepList(_ steps: [String]) -> some View {
        ForEach(Array(steps.enumerated()), id: \.offset) { _, step in
            Label(step, systemImage: "checkmark").lineLimit(2)
        }
    }

    @ViewBuilder
    private var ending: some View {
        if exchange.noIndex == true {
            NoIndex(askedAt: exchange.askedAt, onAskAgain: onAskAgain)
        } else if exchange.status == .failed || exchange.status == .stopped {
            HStack(alignment: .firstTextBaseline, spacing: 10) {
                if exchange.status == .failed {
                    Label(exchange.error ?? "Something went wrong", systemImage: "exclamationmark.triangle.fill")
                        .foregroundStyle(.orange)
                        .textSelection(.enabled)
                } else {
                    Text("Stopped").foregroundStyle(.secondary)
                }
                if let onAskAgain {
                    Button("Try Again", action: onAskAgain).controlSize(.small)
                }
            }
            .font(.callout)
        }
    }

    /// The answer may be in another meeting, which this chat never reads.
    private var homeChatLink: some View {
        Button {
            ui.takeToHomeChat(exchange.question, isRecording: store.recordingFolder != nil)
        } label: {
            Label("Ask all your meetings", systemImage: "arrow.right")
        }
        .buttonStyle(.plain)
        .foregroundStyle(Theme.accent)
        .font(.callout)
        .help("Opens the home chat with this question, for you to send")
    }

    // MARK: - Sources

    private func meeting(_ source: ChatSource) -> Meeting? {
        store.meetings.first { $0.folder.lastPathComponent == source.meetingId }
    }

    private func open(_ source: ChatSource) {
        if let meeting = meeting(source) { ui.open(meeting, at: source.startMs) }
    }

    private var sources: some View {
        VStack(alignment: .leading, spacing: 4) {
            Text("Sources").font(.caption.weight(.semibold)).foregroundStyle(.secondary)
            ForEach(exchange.sources) { source in
                let meeting = meeting(source)
                Button {
                    open(source)
                } label: {
                    HStack(alignment: .firstTextBaseline, spacing: 8) {
                        Text("\(source.number)")
                            .font(.caption.monospacedDigit())
                            .foregroundStyle(Theme.accent)
                            .frame(minWidth: 18)
                            .background(Theme.accent.opacity(0.12), in: RoundedRectangle(cornerRadius: 5))
                        if isInMeeting {
                            // Every source is this meeting.
                            let place = Self.place(source)
                            Text(place.isEmpty ? "This meeting" : place).lineLimit(1).layoutPriority(1)
                            Text(source.text.prefix(120).replacing("\n", with: " ")).foregroundStyle(.secondary).lineLimit(1)
                        } else {
                            Text(meeting?.title ?? source.title).lineLimit(1)
                            Text(Self.detail(source, meeting)).foregroundStyle(.secondary).lineLimit(1)
                        }
                    }
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .disabled(meeting == nil)
                .help(meeting == nil ? "This meeting was deleted" : String(source.text.prefix(400)))
            }
        }
        .font(.callout)
    }

    /// "9 Oct · 00:12:40 · Note"
    private static func detail(_ source: ChatSource, _ meeting: Meeting?) -> String {
        let date = meeting?.startedAt?.formatted(.dateTime.day().month(.abbreviated))
        return [date, place(source)].compactMap { $0 }.filter { !$0.isEmpty }.joined(separator: " · ")
    }

    /// "00:12:40 · Note"
    private static func place(_ source: ChatSource) -> String {
        var parts: [String] = []
        if let ms = source.startMs { parts.append(formatElapsed(Double(ms) / 1000)) }
        switch source.kind {
        case "note": parts.append("Note")
        case "summary": parts.append("Summary")
        case "action_item": parts.append("Action item")
        default: break
        }
        return parts.joined(separator: " · ")
    }

    /// The meetings that kept this question from being answered: they have no summary, or
    /// one from before their transcript, or are not in the search index.
    private var unread: [Meeting] {
        guard exchange.outcome == "not_found" else { return [] }
        var found: [Meeting] = []
        for source in exchange.sources where source.state != "searchable" && source.state != "unreadable" {
            if let meeting = meeting(source), !found.contains(meeting) { found.append(meeting) }
        }
        return found
    }

    private func isNotIndexed(_ meeting: Meeting) -> Bool {
        exchange.sources.contains { $0.meetingId == meeting.folder.lastPathComponent && $0.state == "not_indexed" }
    }
}

private func isWritten(_ file: URL, after date: Date) -> Bool {
    let written = (try? FileManager.default.attributesOfItem(atPath: file.path))?[.modificationDate] as? Date
    return written.map { $0 > date } ?? false
}

/// Nothing can be searched yet: preparing any summarized meeting makes the index for all.
private struct NoIndex: View {
    @EnvironmentObject private var store: MeetingStore
    let askedAt: Date
    let onAskAgain: (() -> Void)?

    var body: some View {
        let meeting = store.meetings.first { $0.hasSummary && $0.hasTranscript }
        let job = meeting.flatMap { store.jobs[$0.id] }
        let failure = meeting.flatMap { store.failures[$0.id] }
        // A failure may have been of one meeting only.
        let isReady = isWritten(SearchUpdater.index, after: askedAt)
        VStack(alignment: .leading, spacing: 10) {
            if job != nil {
                Text("Preparing your meetings for questions.")
            } else if isReady {
                Text(failure == nil ? "Your meetings are ready for questions."
                                    : "Your meetings can be searched, but preparing them ended with an error.")
            } else if meeting == nil {
                Text("Only summarized meetings can be searched. Summarize one first.")
            } else {
                Text("Your meetings are not ready for questions yet. Preparing them is needed only once.")
            }
            if let job {
                JobProgress(label: job)
            } else {
                if let failure {
                    Text(failure).font(.caption).foregroundStyle(.orange).textSelection(.enabled)
                }
                HStack(spacing: 10) {
                    if let meeting, !isReady || failure != nil {
                        Button("Prepare for Questions") { store.enrich(meeting) }
                    }
                    if let onAskAgain {
                        if isReady {
                            Button("Ask Again", action: onAskAgain).buttonStyle(.borderedProminent)
                        } else {
                            Button("Try Again", action: onAskAgain)
                        }
                    }
                }
            }
        }
        .padding(12)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(.quaternary.opacity(0.4), in: RoundedRectangle(cornerRadius: 8))
    }
}

/// What to do about a meeting the answer needed: Summarize it, which also puts it in the
/// search index, then ask again.
private struct UnreadMeeting: View {
    @EnvironmentObject private var store: MeetingStore
    let meeting: Meeting
    let askedAt: Date
    /// It had a good summary already, and only the index was missing it.
    let wasNotIndexed: Bool
    let isInMeeting: Bool
    let onAskAgain: (() -> Void)?

    /// What was missing was written after the question: its summary, or the index.
    private var isReady: Bool {
        isWritten(meeting.folder.appendingPathComponent("summary.md"), after: askedAt)
            || (wasNotIndexed && isWritten(SearchUpdater.index, after: askedAt))
    }

    var body: some View {
        let layout = isInMeeting ? AnyLayout(VStackLayout(alignment: .leading, spacing: 10)) : AnyLayout(HStackLayout(spacing: 10))
        layout {
            VStack(alignment: .leading, spacing: 2) {
                Text(meeting.title).lineLimit(1)
                if let failure = store.failures[meeting.id] {
                    Text(failure).font(.caption).foregroundStyle(.orange).textSelection(.enabled)
                }
            }
            if !isInMeeting { Spacer() }
            if let job = store.jobs[meeting.id] {
                JobProgress(label: job)
            } else if store.recordingFolder == meeting.id {
                Text("Recording").foregroundStyle(.secondary)
            } else if isReady || (wasNotIndexed && meeting.hasSummary) {
                // Asking again is offered in each case: a failure may have been in finding
                // the meeting's type only, which leaves it searchable.
                if !isReady || store.failures[meeting.id] != nil {
                    Button("Prepare for Questions") { store.enrich(meeting) }
                }
                if let onAskAgain {
                    Button("Ask Again", action: onAskAgain).buttonStyle(.borderedProminent)
                } else {
                    Text("Summarized").foregroundStyle(.secondary)
                }
            } else if meeting.hasTranscript {
                Button {
                    store.summarize(meeting)
                } label: {
                    Label("Summarize", systemImage: "sparkles")
                }
                .buttonStyle(.borderedProminent)
            } else if meeting.hasAudio {
                Button("Transcribe & Summarize") { store.transcribe(meeting, thenSummarize: true) }
                    .buttonStyle(.borderedProminent)
            }
        }
        .padding(12)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(.quaternary.opacity(0.4), in: RoundedRectangle(cornerRadius: 8))
    }
}

/// Under the question field: what keeps search from being right, and what to do about it.
struct SearchStatus: View {
    @EnvironmentObject private var store: MeetingStore
    @EnvironmentObject private var search: SearchUpdater
    @ObservedObject var ui: ViewState

    var body: some View {
        VStack(spacing: 10) {
            updateFailure
            outdated
            if let step = search.preparing {
                HStack(spacing: 10) {
                    JobProgress(label: step)
                    Button("Cancel") { search.cancelPrepare() }.controlSize(.small)
                }
            } else {
                offer
            }
        }
    }

    /// The meetings transcribed again after their summary, which are out of search.
    @ViewBuilder
    private var outdated: some View {
        let meetings = store.meetings.filter { search.outdated.contains($0.folder.lastPathComponent) }
        if !meetings.isEmpty {
            VStack(alignment: .leading, spacing: 8) {
                Text(meetings.count == 1
                    ? "This meeting's transcript changed after its summary. Questions can't find it until you summarize it again."
                    : "The transcripts of these meetings changed after their summaries. Questions can't find them until you summarize them again.")
                    .foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true)  // or it is cut to one line
                ForEach(meetings.prefix(Self.outdatedShown)) { outdatedRow($0) }
                if meetings.count > Self.outdatedShown {
                    Text("and \(meetings.count - Self.outdatedShown) more")
                        .foregroundStyle(.secondary)
                        .help(meetings.dropFirst(Self.outdatedShown).map(\.title).joined(separator: "\n"))
                }
            }
            .font(.callout)
            .padding(12)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(.quaternary.opacity(0.4), in: RoundedRectangle(cornerRadius: 8))
        }
    }

    /// So that they don't push the record button away.
    private static let outdatedShown = 3

    private func outdatedRow(_ meeting: Meeting) -> some View {
        HStack(spacing: 10) {
            VStack(alignment: .leading, spacing: 2) {
                Button {
                    ui.open(meeting, at: nil)
                } label: {
                    Text(meeting.title).lineLimit(1)
                }
                .buttonStyle(.plain)
                .help("Open this meeting")
                if let failure = store.failures[meeting.id] {
                    Text(failure).font(.caption).foregroundStyle(.orange).lineLimit(2).textSelection(.enabled)
                }
            }
            Spacer()
            if let job = store.jobs[meeting.id] {
                JobProgress(label: job)
            } else {
                Button("Summarize Again") { store.summarize(meeting) }.controlSize(.small)
            }
        }
    }

    /// Meetings summarized before Minutes answered questions, or whose last step failed.
    @ViewBuilder
    private var offer: some View {
        let ready = store.meetings.filter { $0.hasSummary && $0.hasTranscript && store.jobs[$0.id] == nil }
        let untyped = ready.filter { $0.type == nil }.count
        let isSearchable = FileManager.default.fileExists(atPath: SearchUpdater.index.path)
        let waiting = isSearchable ? untyped : ready.count
        if waiting > 0 {
            VStack(spacing: 6) {
                HStack(spacing: 10) {
                    Text("\(Self.count(waiting, "summarized meeting")) \(waiting == 1 ? "is" : "are") not ready for questions")
                    Button("Prepare for Questions") { search.prepare() }.controlSize(.small)
                }
                .font(.callout)
                if untyped > 0 {
                    Text("Claude finds the type of \(Self.count(untyped, "meeting")), with one short call each. This uses your plan.")
                        .font(.caption)
                        .fixedSize(horizontal: false, vertical: true)
                        .foregroundStyle(.secondary)
                }
                if let failure = search.prepareFailure {
                    Text("Prepare for Questions failed: \(failure)")
                        .font(.caption)
                        .foregroundStyle(.orange)
                        .lineLimit(3)
                        .textSelection(.enabled)
                }
            }
            .multilineTextAlignment(.center)
        }
    }

    private static func count(_ number: Int, _ what: String) -> String {
        "\(number) \(what)\(number == 1 ? "" : "s")"
    }

    @ViewBuilder
    private var updateFailure: some View {
        if let failure = search.updateFailure {
            HStack(alignment: .firstTextBaseline, spacing: 10) {
                Label("Search is out of date, so answers may miss your last changes: \(failure)",
                      systemImage: "exclamationmark.triangle.fill")
                    .foregroundStyle(.orange)
                    .lineLimit(3)
                    .textSelection(.enabled)
                Button("Try Again") { search.update() }.controlSize(.small)
            }
            .font(.callout)
        }
    }
}
