import AppKit
import SwiftUI

final class DetailState: ObservableObject {
    enum Tab: String, CaseIterable, Identifiable {
        case summary = "Summary", transcript = "Transcript", notes = "Notes"
        var id: String { rawValue }
    }

    @Published var tab: Tab
    @Published var search = ""
    @Published var confirmingDelete = false
    /// The attendee editor: your name and everyone else, comma-separated.
    @Published var editingPeople = false
    @Published var yourName = ""
    @Published var others = ""
    /// The label being named by hand ("Other…"), and the name typed so far.
    @Published var naming: String?
    @Published var customName = ""
    /// Typing a type that no meeting has yet, and the text so far.
    @Published var addingType = false
    @Published var newType = ""
    /// The "voices without a name" bar was dismissed for this meeting.
    @Published var hideUnnamed = false
    /// The transcript's turn that a chat's citation points to.
    @Published var cited: CitedTurn?

    struct CitedTurn: Equatable {
        let id = UUID()  // the same one can be cited again, after scrolling away
        let turn: Int
    }

    init(meeting: Meeting, moment: ViewState.Moment?) {
        tab = meeting.hasSummary ? .summary : .transcript
        if let moment { show(moment, of: meeting) }
    }

    func show(_ moment: ViewState.Moment, of meeting: Meeting) {
        guard let ms = moment.ms else {
            if meeting.hasSummary { tab = .summary }
            return
        }
        search = ""  // it may hide the turn
        tab = .transcript
        cited = meeting.text("transcript.md").flatMap { TranscriptView.turn(at: ms, in: $0) }.map { CitedTurn(turn: $0) }
    }
}

/// One meeting: header with actions, then its summary, transcript or notes, with its chat
/// next to them.
struct MeetingDetailView: View {
    @EnvironmentObject private var store: MeetingStore
    @EnvironmentObject private var preferences: Preferences
    @StateObject private var state: DetailState
    let meeting: Meeting
    /// What a citation points to, also when it changes with the meeting already open.
    let moment: ViewState.Moment?
    /// For the chat. Not observed, and neither is `ChatStore`: each letter of a question or
    /// of an answer would draw the whole transcript again.
    let ui: ViewState
    @Binding var isChatOpen: Bool
    let onDeleted: () -> Void

    init(meeting: Meeting, moment: ViewState.Moment?, ui: ViewState, isChatOpen: Binding<Bool>,
         onDeleted: @escaping () -> Void) {
        self.meeting = meeting
        self.moment = moment
        self.ui = ui
        _isChatOpen = isChatOpen
        self.onDeleted = onDeleted
        _state = StateObject(wrappedValue: DetailState(meeting: meeting, moment: moment))
    }

    private var job: String? { store.jobs[meeting.id] }
    private var isRecording: Bool { store.recordingFolder == meeting.id }

    var body: some View {
        VStack(spacing: 0) {
            header
            Divider()
            GeometryReader { space in
                let chatWidth = MeetingChatView.width(in: space.size.width)
                let isCovered = isChatOpen && chatWidth == space.size.width
                ZStack(alignment: .trailing) {
                    page
                        .padding(.trailing, isChatOpen && !isCovered ? chatWidth : 0)
                        .accessibilityHidden(isCovered)
                    if isChatOpen {
                        MeetingChatView(meeting: meeting, ui: ui) { isChatOpen = false }
                            .frame(width: chatWidth)
                    }
                }
                .onAppear {
                    if isCovered && moment != nil { isChatOpen = false }
                }
                .onChange(of: moment) {
                    guard let moment else { return }
                    state.show(moment, of: meeting)
                    // The chat is over what was asked to be seen. Its button brings it back.
                    if isCovered { isChatOpen = false }
                }
            }
        }
        // The window title shows in the Dock menu and Mission Control.
        .navigationTitle(preferences.discreet ? "Minutes" : meeting.title)
        .alert("Who is \(state.naming.map(Self.shortLabel) ?? "this")?", isPresented: namingCustom) {
            TextField("Name", text: $state.customName)
            Button("Save") {
                if let label = state.naming { store.nameSpeaker(meeting, label: label, name: state.customName) }
                state.naming = nil
            }
            Button("Cancel", role: .cancel) { state.naming = nil }
        }
        .alert("What type of meeting was it?", isPresented: $state.addingType) {
            TextField("Such as “planning” or “1:1”", text: $state.newType)
            Button("Save") { store.setType(meeting, name: state.newType) }
            Button("Cancel", role: .cancel) {}
        }
        .confirmationDialog("Move “\(meeting.title)” to the Trash?", isPresented: $state.confirmingDelete) {
            Button("Move to Trash", role: .destructive) {
                store.delete(meeting)
                onDeleted()
            }
        } message: {
            Text("A chat inside this meeting is deleted for good.")
        }
    }

    private var page: some View {
        ScrollViewReader { proxy in
            ScrollView {
                content
                    .padding(.horizontal, 28)
                    .padding(.vertical, 22)
                    .frame(maxWidth: 820, alignment: .leading)
                    .frame(maxWidth: .infinity)
            }
            .onAppear { scroll(to: state.cited, proxy) }
            .onChange(of: state.cited) { scroll(to: state.cited, proxy) }
        }
    }

    private func scroll(to cited: DetailState.CitedTurn?, _ proxy: ScrollViewProxy) {
        guard let cited else { return }
        // Once it is laid out.
        DispatchQueue.main.async { proxy.scrollTo(cited.turn, anchor: .center) }
    }

    // MARK: - Header

    private var header: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack(alignment: .top) {
                VStack(alignment: .leading, spacing: 4) {
                    Text(meeting.title)
                        .font(.title2.bold())
                        .lineLimit(1)
                        .textSelection(.enabled)
                    if !details.isEmpty {
                        Text(details)
                            .font(.callout)
                            .foregroundStyle(.secondary)
                    }
                    HStack(spacing: 14) {
                        peopleButton
                        typeMenu
                    }
                }
                Spacer()
                actions
            }
            if let job {
                JobProgress(label: job)
            } else if let failure = store.failures[meeting.id] {
                Label(failure, systemImage: "exclamationmark.triangle.fill")
                    .font(.callout)
                    .foregroundStyle(.orange)
                    .lineLimit(3)
                    .textSelection(.enabled)
            }
            HStack {
                Picker("View", selection: $state.tab.animation(.easeInOut(duration: 0.15))) {
                    ForEach(DetailState.Tab.allCases) { Text($0.rawValue).tag($0) }
                }
                .pickerStyle(.segmented)
                .labelsHidden()
                .fixedSize()
                Spacer()
                Toggle(isOn: $isChatOpen) {
                    Label("Ask", systemImage: "bubble.left.and.bubble.right")
                }
                .toggleStyle(.button)
                .help(isChatOpen ? "Close this meeting's chat" : "Ask about this meeting")
            }
        }
        .padding(.horizontal, 20)
        .padding(.vertical, 16)
    }

    // MARK: - Type

    /// What kind of meeting it was: Summarize finds it, and the user can change it.
    private var typeMenu: some View {
        Menu {
            ForEach(store.types, id: \.name) { type in
                Toggle(type.name, isOn: Binding(get: { meeting.type?.name == type.name },
                                                set: { _ in store.setType(meeting, name: type.name) }))
            }
            Divider()
            Button("New Type…") {
                state.newType = ""
                state.addingType = true
            }
        } label: {
            Label(meeting.type?.name ?? "Add a type", systemImage: "tag")
                .font(.callout)
                .foregroundStyle(meeting.type == nil ? Color.accentColor : Color.secondary)
        }
        // Not .borderlessButton, which draws the label in its own color, size and margin.
        .menuStyle(.button)
        .buttonStyle(.plain)
        .menuIndicator(.hidden)
        .fixedSize()
        .help("The type of meeting, for questions such as “which planning meetings did I have?”. Rename and merge types in Settings.")
    }

    // MARK: - People

    /// Who took part, as typed by the user: the summary and voice separation use it.
    private var peopleButton: some View {
        Button {
            state.yourName = preferences.yourName
            state.others = meeting.others.joined(separator: ", ")
            state.editingPeople = true
        } label: {
            Label(meeting.others.isEmpty ? "Add who took part" : meeting.others.joined(separator: ", "),
                  systemImage: "person.2")
                .font(.callout)
                .foregroundStyle(meeting.others.isEmpty ? Color.accentColor : Color.secondary)
                .lineLimit(1)
        }
        .buttonStyle(.plain)
        .help("Names help tell the voices apart and name them in the transcript and summary")
        .popover(isPresented: $state.editingPeople, arrowEdge: .bottom) {
            VStack(alignment: .leading, spacing: 10) {
                Text("Who took part").font(.headline)
                TextField("Your name", text: $state.yourName)
                TextField("Everyone else, separated by commas", text: $state.others)
                    .frame(minWidth: 320)
                Text("Used the next time you transcribe or summarize.")
                    .font(.caption)
                    .foregroundStyle(.secondary)
                HStack {
                    Spacer()
                    Button("Cancel") { state.editingPeople = false }
                    Button("Save") {
                        preferences.yourName = state.yourName.trimmingCharacters(in: .whitespaces)
                        store.setAttendees(meeting, others: state.others.components(separatedBy: ","))
                        state.editingPeople = false
                    }
                    .keyboardShortcut(.defaultAction)
                }
            }
            .padding(16)
        }
    }

    /// Label → the name the app shows for it.
    private var shownNames: [String: String] {
        var names: [String: String] = [:]
        for entry in meeting.speakerNames where entry.shown { names[entry.label] = entry.name }
        return names
    }

    /// Label → a name the summary guessed but is not sure of, offered first.
    private var suggestions: [String: String] {
        var names: [String: String] = [:]
        for entry in meeting.speakerNames where !entry.shown { names[entry.label] = entry.name }
        return names
    }

    private var namingCustom: Binding<Bool> {
        Binding(get: { state.naming != nil }, set: { if !$0 { state.naming = nil } })
    }

    private func nameSpeaker(_ label: String, _ name: String) {
        store.nameSpeaker(meeting, label: label, name: name)
    }

    private func askName(_ label: String) {
        state.customName = suggestions[label] ?? shownNames[label] ?? ""
        state.naming = label
    }

    /// "Speaker 2" for "Them (Speaker 2)".
    static func shortLabel(_ label: String) -> String {
        Theme.speakerNumber(label).map { "Speaker \($0)" } ?? label
    }

    /// A slim bar over the transcript for the remote voices left without a name.
    @ViewBuilder
    private func unnamedBar(_ transcript: String) -> some View {
        let labels = TranscriptView.remoteLabels(transcript).filter { shownNames[$0] == nil }
        if !labels.isEmpty && !state.hideUnnamed {
            HStack(spacing: 10) {
                Image(systemName: "person.crop.circle.badge.questionmark").foregroundStyle(.secondary)
                Text(labels.count == 1 ? "One voice has no name yet:" : "\(labels.count) voices have no name yet:")
                    .foregroundStyle(.secondary)
                ForEach(labels, id: \.self) { label in
                    SpeakerMenu(label: label, current: nil, suggestion: suggestions[label],
                                attendees: meeting.others,
                                onName: { nameSpeaker($0, $1) }, onOther: { askName($0) }) {
                        Text(Self.shortLabel(label)).foregroundStyle(Theme.color(forSpeaker: label))
                    }
                }
                Spacer()
                Button {
                    state.hideUnnamed = true
                } label: {
                    Image(systemName: "xmark").foregroundStyle(.tertiary)
                }
                .buttonStyle(.plain)
                .help("Hide")
            }
            .font(.callout)
            .padding(.horizontal, 12)
            .padding(.vertical, 8)
            .background(.quaternary.opacity(0.4), in: RoundedRectangle(cornerRadius: 8))
            .padding(.bottom, 14)
        }
    }

    /// "Thursday, 6 November 2026 at 09:30 · 47 min · Português"
    private var details: String {
        var parts: [String] = []
        if let date = meeting.startedAt {
            parts.append(date.formatted(date: .complete, time: .shortened))
        }
        if let duration = meeting.duration {
            parts.append(formatDuration(duration))
        }
        if let language = TranscriptLanguage(rawValue: meeting.language), language != .auto {
            parts.append(language.label)
        }
        return parts.joined(separator: " · ")
    }

    private var actions: some View {
        HStack(spacing: 8) {
            if isRecording {
                EmptyView()
            } else if job != nil {
                Button("Cancel") { store.cancel(meeting) }
            } else if !meeting.hasTranscript && meeting.hasAudio {
                Button("Transcribe", action: transcribe)
                Button("Transcribe & Summarize", action: transcribeAndSummarize)
                    .buttonStyle(.borderedProminent)
            } else if meeting.hasTranscript && !meeting.hasSummary {
                Button(action: summarize) {
                    Label("Summarize", systemImage: "sparkles")
                }
                .buttonStyle(.borderedProminent)
            }
            Menu {
                if let summary = meeting.text("summary.md") {
                    Button("Copy Summary") { copy(summary) }
                }
                if let transcript = meeting.text("transcript.md") {
                    Button("Copy Transcript") { copy(transcript) }
                }
                Divider()
                Button(meeting.hasSummary ? "Summarize Again" : "Summarize") { store.summarize(meeting) }
                    .disabled(job != nil || !meeting.hasTranscript)
                Button("Prepare for Questions") { store.enrich(meeting) }
                    .disabled(job != nil || !meeting.hasTranscript || !meeting.hasSummary)
                Button(meeting.hasTranscript ? "Transcribe Again" : "Transcribe") { store.transcribe(meeting) }
                    .disabled(job != nil || isRecording || !meeting.hasAudio)
                Divider()
                Button("Open Folder") { store.openFolder(meeting) }
                Button("Open in VS Code") { store.openInVSCode(meeting) }
                Button("Copy Folder Path") { store.copyFolderPath(meeting) }
                Divider()
                Button("Delete Audio") { store.deleteAudio(meeting) }
                    .disabled(job != nil || isRecording || !meeting.hasAudio || !meeting.hasTranscript)
                Button("Delete Meeting…", role: .destructive) { state.confirmingDelete = true }
                    .disabled(job != nil || isRecording)
            } label: {
                Image(systemName: "ellipsis.circle")
            }
            .menuStyle(.borderlessButton)
            .fixedSize()
            .help("More actions")
        }
    }

    private func transcribe() {
        store.transcribe(meeting)
        state.tab = .transcript
    }

    private func transcribeAndSummarize() {
        store.transcribe(meeting, thenSummarize: true)
        state.tab = .summary
    }

    private func summarize() {
        store.summarize(meeting)
        state.tab = .summary
    }

    // MARK: - Content

    @ViewBuilder
    private var content: some View {
        switch state.tab {
        case .summary:
            if let summary = meeting.text("summary.md") {
                MarkdownView(markdown: summary)
            } else if let job {
                working(job)
            } else if isRecording {
                recording
            } else if meeting.hasTranscript {
                EmptyState(symbol: "sparkles", title: "No summary yet",
                           message: "Claude writes one from the transcript, built around your notes.") {
                    Button("Summarize", action: summarize).buttonStyle(.borderedProminent)
                }
            } else if meeting.hasAudio {
                EmptyState(symbol: "waveform", title: "Not transcribed yet",
                           message: "The summary is written from the transcript. Transcribing takes a few minutes and runs on this Mac.") {
                    Button("Transcribe & Summarize", action: transcribeAndSummarize).buttonStyle(.borderedProminent)
                }
            } else {
                EmptyState(symbol: "doc", title: "No summary", message: "This meeting has no audio or transcript.")
            }
        case .transcript:
            if let transcript = meeting.text("transcript.md") {
                VStack(alignment: .leading, spacing: 0) {
                    unnamedBar(transcript)
                    TranscriptView(markdown: transcript, search: $state.search, names: shownNames,
                                   suggestions: suggestions, attendees: meeting.others, highlighted: state.cited?.turn,
                                   onName: { nameSpeaker($0, $1) }, onOther: { askName($0) })
                }
            } else if let job {
                working(job)
            } else if isRecording {
                recording
            } else if meeting.hasAudio {
                EmptyState(symbol: "waveform", title: "Not transcribed yet",
                           message: "Transcribe when your Mac can spare a few minutes. It runs on this Mac, and nothing leaves it.") {
                    Button("Transcribe", action: transcribe).buttonStyle(.borderedProminent)
                }
            } else {
                EmptyState(symbol: "text.alignleft", title: "No transcript", message: "This meeting has no audio to transcribe.")
            }
        case .notes:
            let notes = meeting.text("notes.md").map(MarkdownView.parse) ?? []
            if notes.contains(where: { if case .bullet = $0 { return true } else { return false } }) {
                MarkdownView(markdown: meeting.text("notes.md") ?? "")
            } else {
                EmptyState(symbol: "note.text", title: "No notes",
                           message: "Notes typed while recording show up here, stamped with the time.")
            }
        }
    }

    private var recording: some View {
        EmptyState(symbol: "record.circle", title: "Recording in progress",
                   message: "Transcribe once the meeting ends.")
    }

    private func working(_ job: String) -> some View {
        VStack(spacing: 12) {
            ProgressView()
            Text(job).foregroundStyle(.secondary)
        }
        .frame(maxWidth: .infinity, minHeight: 260)
    }

    private func copy(_ text: String) {
        NSPasteboard.general.clearContents()
        NSPasteboard.general.setString(text, forType: .string)
    }
}

/// An icon, a title, a sentence and the action that fills the gap.
struct EmptyState<Actions: View>: View {
    let symbol: String
    let title: String
    let message: String
    @ViewBuilder var actions: () -> Actions

    var body: some View {
        VStack(spacing: 10) {
            Image(systemName: symbol)
                .font(.system(size: 34, weight: .light))
                .foregroundStyle(.tertiary)
                .padding(.bottom, 4)
            Text(title).font(.title3.weight(.semibold))
            Text(message)
                .foregroundStyle(.secondary)
                .multilineTextAlignment(.center)
                .frame(maxWidth: 380)
            actions().padding(.top, 6)
        }
        .frame(maxWidth: .infinity, minHeight: 300)
    }
}

extension EmptyState where Actions == EmptyView {
    init(symbol: String, title: String, message: String) {
        self.init(symbol: symbol, title: title, message: message) { EmptyView() }
    }
}

/// A job's STATUS line, with a bar when the line counts steps ("Finding speech (3/12)").
struct JobProgress: View {
    let label: String

    var body: some View {
        HStack(spacing: 10) {
            if let fraction = Self.fraction(of: label) {
                ProgressView(value: fraction)
                    .frame(maxWidth: 160)
            } else {
                ProgressView().controlSize(.small)
            }
            Text(label)
                .font(.callout)
                .foregroundStyle(.secondary)
                .lineLimit(1)
        }
        .animation(.easeInOut, value: label)
    }

    static func fraction(of label: String) -> Double? {
        guard let match = label.firstMatch(of: #/\((\d+)/(\d+)\)/#),
              let done = Double(match.1), let total = Double(match.2), total > 0 else { return nil }
        return min(max((done - 1) / total, 0), 1)
    }
}

/// transcript.md rendered as a conversation, one block per turn. The merge
/// already joins a speaker's lines across short pauses, so two turns in a row
/// by the same speaker mean a long pause: they stay apart, each with its time.
struct TranscriptView: View {
    let markdown: String
    @Binding var search: String
    /// Label → the name shown instead of it (speakers.json).
    var names: [String: String] = [:]
    var suggestions: [String: String] = [:]
    var attendees: [String] = []
    /// The id of the turn a citation points to.
    var highlighted: Int?
    var onName: (String, String) -> Void = { _, _ in }
    var onOther: (String) -> Void = { _ in }

    struct Turn: Identifiable {
        let id: Int
        let time: String
        let speaker: String
        let text: String
    }

    var body: some View {
        let turns = Self.parse(markdown)
        let query = search.trimmingCharacters(in: .whitespaces)
        let shown = query.isEmpty ? turns : turns.filter { $0.text.localizedCaseInsensitiveContains(query) }
        VStack(alignment: .leading, spacing: 18) {
            HStack {
                HStack(spacing: 6) {
                    Image(systemName: "magnifyingglass").foregroundStyle(.secondary)
                    TextField("Search transcript", text: $search)
                        .textFieldStyle(.plain)
                    if !search.isEmpty {
                        Button {
                            search = ""
                        } label: {
                            Image(systemName: "xmark.circle.fill").foregroundStyle(.tertiary)
                        }
                        .buttonStyle(.plain)
                    }
                }
                .padding(.horizontal, 8)
                .padding(.vertical, 5)
                .background(.quaternary.opacity(0.6), in: RoundedRectangle(cornerRadius: 7))
                .frame(maxWidth: 300)
                Spacer()
                if !query.isEmpty {
                    Text(shown.count == 1 ? "1 match" : "\(shown.count) matches")
                        .font(.callout)
                        .foregroundStyle(.secondary)
                }
            }
            if shown.isEmpty {
                Text(query.isEmpty ? "The transcript is empty." : "No matches.")
                    .foregroundStyle(.secondary)
                    .frame(maxWidth: .infinity, minHeight: 120)
            }
            // Lazy: a two-hour meeting has thousands of lines.
            LazyVStack(alignment: .leading, spacing: 16) {
                ForEach(shown) { turn in
                    turnView(turn)
                }
            }
        }
    }

    private func turnView(_ turn: Turn) -> some View {
        let color = Theme.color(forSpeaker: turn.speaker)
        return HStack(alignment: .top, spacing: 12) {
            // "Them (Speaker 2)" shows 2; every other label its initial.
            Text(Theme.speakerNumber(turn.speaker).map(String.init) ?? String(turn.speaker.prefix(1)))
                .font(.caption.bold())
                .foregroundStyle(.white)
                .frame(width: 24, height: 24)
                .background(color.gradient, in: Circle())
            VStack(alignment: .leading, spacing: 4) {
                HStack(spacing: 8) {
                    if turn.speaker.hasPrefix("Them") {
                        // Click a remote voice to say who it is.
                        SpeakerMenu(label: turn.speaker, current: names[turn.speaker],
                                    suggestion: suggestions[turn.speaker], attendees: attendees,
                                    onName: onName, onOther: onOther) {
                            Text(names[turn.speaker] ?? turn.speaker).font(.callout.bold()).foregroundStyle(color)
                        }
                    } else {
                        Text(turn.speaker).font(.callout.bold()).foregroundStyle(color)
                    }
                    Text(turn.time).font(.caption.monospacedDigit()).foregroundStyle(.secondary)
                }
                Text(turn.text)
                    .lineSpacing(3)
                    .textSelection(.enabled)
                    .frame(maxWidth: .infinity, alignment: .leading)
            }
        }
        .padding(8)
        .background(turn.id == highlighted ? Theme.accent.opacity(0.14) : .clear, in: RoundedRectangle(cornerRadius: 8))
        .padding(-8)
    }

    /// The id of the last turn that starts at `ms` or before it, or of the first turn.
    static func turn(at ms: Int, in markdown: String) -> Int? {
        let turns = parse(markdown)
        let started = turns.last { turn in
            let parts = turn.time.split(separator: ":").compactMap { Int($0) }
            return parts.count == 3 && ((parts[0] * 60 + parts[1]) * 60 + parts[2]) * 1000 <= ms
        }
        return (started ?? turns.first)?.id
    }

    /// The "Them" labels, in order of first appearance.
    static func remoteLabels(_ markdown: String) -> [String] {
        var seen: [String] = []
        for turn in parse(markdown) where turn.speaker.hasPrefix("Them") && !seen.contains(turn.speaker) {
            seen.append(turn.speaker)
        }
        return seen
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
}

/// A menu over a remote voice's label: the summary's guess, the attendees, a
/// typed name, or forgetting the name given.
struct SpeakerMenu<Title: View>: View {
    let label: String
    let current: String?
    let suggestion: String?
    let attendees: [String]
    let onName: (String, String) -> Void
    let onOther: (String) -> Void
    @ViewBuilder var title: () -> Title

    var body: some View {
        Menu {
            if let suggestion, suggestion != current {
                Button("\(suggestion) (suggested)") { onName(label, suggestion) }
                Divider()
            }
            ForEach(attendees.filter { $0 != current && $0 != suggestion }, id: \.self) { person in
                Button(person) { onName(label, person) }
            }
            Button("Other…") { onOther(label) }
            if current != nil {
                Divider()
                Button("Forget This Name") { onName(label, "") }
            }
        } label: {
            title()
        }
        // Not .borderlessButton, which draws the label in its own color, size and margin.
        .menuStyle(.button)
        .buttonStyle(.plain)
        .menuIndicator(.hidden)
        .fixedSize()
        .help("Who is this?")
    }
}
