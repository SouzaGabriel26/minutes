import SwiftUI

final class ChatViewState: ObservableObject {
    @Published var deleting: Conversation?
}

/// Under the question field: how much of the conversation Claude reads, and what it spent.
struct UsageLine: View {
    let usage: ChatUsage
    /// Not where it is narrow: the numbers say the same.
    var showsBar = true

    var body: some View {
        HStack(spacing: 8) {
            if showsBar {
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
        .font(.system(size: 11))
        .monospacedDigit()
        .lineLimit(1)
        .minimumScaleFactor(0.8)
        .foregroundStyle(.secondary)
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
        Group {
            if let open {
                ConversationView(conversation: open, ui: ui)
                    .id(open.id)
                    .toolbar { toolbar(open) }
            } else {
                list
            }
        }
        .navigationTitle(preferences.discreet ? "Minutes" : open?.title ?? "Ask")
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

    @ToolbarContentBuilder
    private func toolbar(_ open: Conversation) -> some ToolbarContent {
        ToolbarItem(placement: .navigation) {
            Button { ui.conversation = nil } label: {
                Label("All chats", systemImage: "chevron.left")
            }
            .help("All chats")
        }
        ToolbarItem(placement: .primaryAction) {
            Button { state.deleting = open } label: {
                Label("Delete this chat", systemImage: "trash")
            }
            .help("Delete this chat")
        }
    }

    private var list: some View {
        ScrollView {
            LazyVStack(alignment: .leading, spacing: 2) {
                Text("Ask your meetings").font(.pageTitle).padding(.horizontal, 16)
                Text("Answers come from your summarized meetings, and show where each thing was said.")
                    .font(.reading)
                    .foregroundStyle(.secondary)
                    .padding(.horizontal, 16)
                    .padding(.top, 6)
                    .padding(.bottom, 24)
                if chats.home.isEmpty { examples }
                ForEach(chats.home) { chat in
                    Button { ui.conversation = chat.id } label: { row(chat) }
                        .buttonStyle(RowButtonStyle())
                        .contextMenu {
                            Button("Delete…", role: .destructive) { state.deleting = chat }
                        }
                }
            }
            .frame(maxWidth: Theme.pageWidth, alignment: .leading)
            .padding(.horizontal, 24)
            .padding(.top, 20)
            .padding(.bottom, Theme.capsuleClearance)
            .frame(maxWidth: .infinity)
        }
    }

    private func row(_ chat: Conversation) -> some View {
        HStack(spacing: 14) {
            Text(chat.title).font(.rowTitle).lineLimit(1)
            Spacer()
            if chat.isAnswering { ProgressView().controlSize(.small) }
            Text(chat.lastAskedAt.formatted(date: .abbreviated, time: .shortened))
                .font(.detail)
                .foregroundStyle(.secondary)
        }
        .padding(.horizontal, 16)
        .padding(.vertical, 12)
    }

    private var examples: some View {
        ExampleQuestions(questions: ["What did I say I would do this week?", "What was decided in my last meeting?",
                                     "Which meetings talked about the launch date?"]) {
            ui.followUp.text = $0
            ui.focusQuestion()
        }
        .padding(.horizontal, 16)
    }
}

/// Questions to start from. A click writes one in the field and does not ask it: a question
/// spends the user's plan.
struct ExampleQuestions: View {
    let questions: [String]
    let onPick: (String) -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            ForEach(questions, id: \.self) { question in
                Button { onPick(question) } label: {
                    Text(question).font(.reading).padding(.horizontal, 16).padding(.vertical, 12)
                }
                .buttonStyle(RowButtonStyle(fill: Theme.fill))
            }
        }
    }
}

struct ConversationView: View {
    @EnvironmentObject private var chats: ChatStore
    let conversation: Conversation
    @ObservedObject var ui: ViewState
    /// Left free at the end of the page, for what floats over it.
    var clearance = Theme.capsuleClearance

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
                                .frame(minHeight: isLast ? max(0, geometry.size.height - 20 - clearance) : nil,
                                       alignment: .top)
                        }
                    }
                    .frame(maxWidth: Theme.pageWidth)
                    .padding(.horizontal, isInMeeting ? 20 : 40)
                    .padding(.top, 20)
                    .padding(.bottom, clearance)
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
                .font(.reading)
                .lineSpacing(3)
                .foregroundStyle(Theme.onFill)
                .textSelection(.enabled)
                .fixedSize(horizontal: false, vertical: true)  // or the last one is cut to one line
                .padding(.horizontal, 16)
                .padding(.vertical, 10)
                .background(Theme.accent, in: RoundedRectangle(cornerRadius: 20, style: .continuous))
                .frame(maxWidth: .infinity, alignment: .trailing)
                .padding(.leading, isInMeeting ? 32 : 90)
            steps
            if !exchange.text.isEmpty {
                MarkdownView(markdown: exchange.text, citations: exchange.sources.map(\.number))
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
                && !exchange.sources.contains(where: { $0.state != "searchable" }) { askEveryMeeting }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    @ViewBuilder
    private var steps: some View {
        if exchange.status == .answering && exchange.text.isEmpty {
            VStack(alignment: .leading, spacing: 8) {
                stepList(exchange.steps)
                HStack(spacing: 9) {
                    ProgressRing(fraction: nil).frame(width: 18)
                    Text(exchange.steps.isEmpty ? "Thinking…" : "Working on it…")
                }
            }
            .foregroundStyle(.secondary)
            .motion(Motion.swap, value: exchange.steps.count)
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
            HStack(alignment: .firstTextBaseline, spacing: 9) {
                Image(systemName: "checkmark")
                    .font(.system(size: 11, weight: .semibold))
                    .foregroundStyle(Theme.success)
                    .frame(width: 18)
                Text(step).lineLimit(2)
            }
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
                        .foregroundStyle(Theme.warning)
                        .textSelection(.enabled)
                } else {
                    Text("Stopped").foregroundStyle(.secondary)
                }
                if let onAskAgain {
                    Button("Try Again", action: onAskAgain).buttonStyle(PillButtonStyle(height: 26))
                }
            }
            .font(.callout)
        }
    }

    /// The answer may be in another meeting, which this chat never reads.
    private var askEveryMeeting: some View {
        Button("Ask all your meetings") { ui.takeToAsk(exchange.question) }
            .buttonStyle(PillButtonStyle())
            .help("Opens Ask with this question, for you to send")
    }

    // MARK: - Sources

    private func meeting(_ source: ChatSource) -> Meeting? {
        if let meeting = store.meetings.first(where: { $0.folder.lastPathComponent == source.meetingId }) { return meeting }
        // Cited while it was recording: Stop then put the title in the folder's name, after
        // the "2026-11-05 14h00" it starts with.
        guard source.meetingId.wholeMatch(of: #/\d{4}-\d\d-\d\d \d\dh\d\d Meeting( \d+)?/#) != nil else { return nil }
        let sameMinute = store.meetings.filter { $0.folder.lastPathComponent.hasPrefix(source.meetingId.prefix(16)) }
        return sameMinute.count == 1 ? sameMinute[0] : nil
    }

    private func open(_ source: ChatSource) {
        if let meeting = meeting(source) { ui.open(meeting, at: source.startMs) }
    }

    private var sources: some View {
        LazyVGrid(columns: [GridItem(.adaptive(minimum: 190), spacing: 10, alignment: .top)], alignment: .leading, spacing: 10) {
            ForEach(exchange.sources) { source in
                let meeting = meeting(source)
                Button { open(source) } label: { card(source, meeting) }
                    .buttonStyle(RowButtonStyle(fill: Theme.fill))
                    .disabled(meeting == nil)
                    .help(meeting == nil ? "This meeting was deleted" : String(source.text.prefix(400)))
            }
        }
    }

    private func card(_ source: ChatSource, _ meeting: Meeting?) -> some View {
        // In a meeting's chat every source is that meeting, so its place is the title.
        let place = Self.place(source)
        return VStack(alignment: .leading, spacing: 6) {
            HStack(spacing: 8) {
                Text("\(source.number)")
                    .font(.system(size: 11, weight: .semibold).monospacedDigit())
                    .foregroundStyle(Theme.accent)
                    .frame(minWidth: 20, minHeight: 20)
                    .background(Theme.selection, in: Capsule())
                Text(isInMeeting ? (place.isEmpty ? "This meeting" : place) : meeting?.title ?? source.title)
                    .fontWeight(.semibold)
                    .lineLimit(1)
            }
            Text(source.text)
                .foregroundStyle(.secondary)
                .lineLimit(3)
                .multilineTextAlignment(.leading)
                .frame(maxWidth: .infinity, alignment: .leading)
            if !isInMeeting {
                let date = meeting?.startedAt?.formatted(.dateTime.day().month(.abbreviated))
                Text([date, place].compactMap { $0 }.filter { !$0.isEmpty }.joined(separator: " · "))
                    .font(.detail)
                    .foregroundStyle(.secondary)
                    .lineLimit(1)
            }
        }
        .padding(12)
    }

    /// "12:40 · Note"
    private static func place(_ source: ChatSource) -> String {
        var parts: [String] = []
        if let ms = source.startMs { parts.append(shortTime(formatElapsed(Double(ms) / 1000))) }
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
                    Text(failure).font(.caption).foregroundStyle(Theme.warning).textSelection(.enabled)
                }
                HStack(spacing: 10) {
                    if let meeting, !isReady || failure != nil {
                        Button("Prepare for Questions") { store.enrich(meeting) }.buttonStyle(PillButtonStyle())
                    }
                    if let onAskAgain {
                        if isReady {
                            Button("Ask Again", action: onAskAgain).buttonStyle(PillButtonStyle(kind: .primary))
                        } else {
                            Button("Try Again", action: onAskAgain).buttonStyle(PillButtonStyle())
                        }
                    }
                }
            }
        }
        .notice()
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
                    Text(failure).font(.caption).foregroundStyle(Theme.warning).textSelection(.enabled)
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
                    Button("Prepare for Questions") { store.enrich(meeting) }.buttonStyle(PillButtonStyle())
                }
                if let onAskAgain {
                    Button("Ask Again", action: onAskAgain).buttonStyle(PillButtonStyle(kind: .primary))
                } else {
                    Text("Summarized").foregroundStyle(.secondary)
                }
            } else if meeting.hasTranscript {
                Button {
                    store.summarize(meeting)
                } label: {
                    Label("Summarize", systemImage: "sparkles")
                }
                .buttonStyle(PillButtonStyle(kind: .primary))
            } else if meeting.hasAudio {
                Button("Transcribe & Summarize") { store.transcribe(meeting, thenSummarize: true) }
                    .buttonStyle(PillButtonStyle(kind: .primary))
            }
        }
        .notice()
    }
}

/// On Home: what keeps search from being right, and what to do about it.
struct SearchStatus: View {
    @EnvironmentObject private var store: MeetingStore
    @EnvironmentObject private var search: SearchUpdater
    @ObservedObject var ui: ViewState

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            updateFailure
            outdated
            if let step = search.preparing {
                HStack(spacing: 10) {
                    JobProgress(label: step)
                    Button("Cancel") { search.cancelPrepare() }.buttonStyle(PillButtonStyle(height: 26))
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
            .notice()
        }
    }

    /// So that they don't push the meetings away.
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
                    Text(failure).font(.caption).foregroundStyle(Theme.warning).lineLimit(2).textSelection(.enabled)
                }
            }
            Spacer()
            if let job = store.jobs[meeting.id] {
                JobProgress(label: job)
            } else {
                Button("Summarize Again") { store.summarize(meeting) }.buttonStyle(PillButtonStyle(height: 26))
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
            VStack(alignment: .leading, spacing: 6) {
                HStack(spacing: 10) {
                    Text("\(Self.count(waiting, "summarized meeting")) \(waiting == 1 ? "is" : "are") not ready for questions")
                    Button("Prepare for Questions") { search.prepare() }.buttonStyle(PillButtonStyle(height: 26))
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
                        .foregroundStyle(Theme.warning)
                        .lineLimit(3)
                        .textSelection(.enabled)
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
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
                    .foregroundStyle(Theme.warning)
                    .lineLimit(3)
                    .textSelection(.enabled)
                Button("Try Again") { search.update() }.buttonStyle(PillButtonStyle(height: 26))
            }
            .font(.callout)
        }
    }
}
