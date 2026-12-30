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
    /// The label being named by hand ("Other…"), and the name typed so far.
    @Published var naming: String?
    @Published var customName = ""
    /// Typing a type that no meeting has yet, and the text so far.
    @Published var addingType = false
    @Published var newType = ""
    /// The "voices without a name" bar was dismissed for this meeting.
    @Published var hideUnnamed = false
    /// The transcript's turn to show: a chat's citation, or a moment clicked on this page.
    @Published var turn: Int?
    /// Counts the clicks on a moment, so the same one twice scrolls twice.
    @Published var jumps = 0
    /// "Copy" just worked.
    @Published var copied = false
    /// Not published: what the page reads while it is drawn.
    let files: MeetingFiles

    init(meeting: Meeting, moment: ViewState.Moment?) {
        tab = .summary  // without a summary, it has the next step
        files = MeetingFiles(folder: meeting.folder)
        if let moment { show(moment) }
    }

    /// Opens what a citation points to.
    func show(_ moment: ViewState.Moment) {
        if let ms = moment.ms { show(ms: ms) } else { tab = .summary }
    }

    /// Opens the transcript at a moment.
    func show(ms: Int) {
        guard let turns = files.turns else { return }
        search = ""  // it may hide the turn
        tab = .transcript
        turn = Transcript.turn(at: ms, in: turns)
        jumps += 1
    }
}

/// A meeting's texts, read again only when the file changes: the page is drawn far more often
/// than that, and a long transcript takes time to parse.
final class MeetingFiles {
    private let folder: URL
    private var texts: [String: (written: Date, text: String)] = [:]
    private var parsed: (written: Date, turns: [Transcript.Turn])?

    init(folder: URL) { self.folder = folder }

    func text(_ file: String) -> String? { read(file)?.text }

    var turns: [Transcript.Turn]? {
        guard let file = read("transcript.md") else { return nil }
        if let parsed, parsed.written == file.written { return parsed.turns }
        let turns = Transcript.parse(file.text)
        parsed = (file.written, turns)
        return turns
    }

    private func read(_ file: String) -> (written: Date, text: String)? {
        let url = folder.appendingPathComponent(file)
        guard let written = (try? FileManager.default.attributesOfItem(atPath: url.path))?[.modificationDate] as? Date
        else { return nil }
        if let known = texts[file], known.written == written { return known }
        guard let text = try? String(contentsOf: url, encoding: .utf8) else { return nil }
        texts[file] = (written, text)
        return (written, text)
    }
}

/// One meeting: header with actions, then its summary, transcript or notes, with its chat
/// next to them.
struct MeetingDetailView: View {
    @EnvironmentObject private var store: MeetingStore
    @EnvironmentObject private var preferences: Preferences
    @EnvironmentObject private var glimpses: Glimpses
    @StateObject private var state: DetailState
    let meeting: Meeting
    /// What a citation points to, also when it changes with the meeting already open.
    let moment: ViewState.Moment?
    /// For the chat. Not observed, and neither is `ChatStore`: each word of an answer would
    /// draw the whole transcript again.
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

    var body: some View {
        GeometryReader { space in
            let chatWidth = MeetingChatView.width(in: space.size.width)
            let isCovered = isChatOpen && chatWidth == space.size.width
            ZStack(alignment: .trailing) {
                page
                    .padding(.trailing, isChatOpen && !isCovered ? chatWidth : 0)
                    .accessibilityHidden(isCovered)
                if isChatOpen {
                    MeetingChatView(meeting: meeting, ui: ui, isCovering: isCovered) { isChatOpen = false }
                        .frame(width: chatWidth)
                }
            }
            .onAppear {
                if isCovered && moment != nil { isChatOpen = false }
            }
            .onChange(of: state.tab) {
                if isCovered { isChatOpen = false }  // or the tab would seem to do nothing
            }
            .onChange(of: moment) {
                guard let moment else { return }
                state.show(moment)
                // The chat is over what was asked to be seen. Its button brings it back.
                if isCovered { isChatOpen = false }
            }
        }
        .toolbar { toolbar }
        .task(id: [job == nil, meeting.hasTranscript, meeting.hasSummary]) { await glimpses.load(meeting) }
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
                VStack(alignment: .leading, spacing: 0) {
                    header
                    content.padding(.top, 26)
                }
                .frame(maxWidth: Theme.pageWidth, alignment: .leading)
                .padding(.horizontal, 40)
                .padding(.top, 20)
                .padding(.bottom, Theme.capsuleClearance)
                .frame(maxWidth: .infinity)
            }
            .clearToolbarEdge()
            .onAppear { show(state.turn, proxy) }
            .onChange(of: state.jumps) { show(state.turn, proxy) }
        }
    }

    private func show(_ turn: Int?, _ proxy: ScrollViewProxy) {
        guard let turn else { return }
        // Once it is laid out.
        DispatchQueue.main.async { proxy.scrollTo(turn, anchor: .center) }
    }

    // MARK: - Header

    private var header: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(meeting.title)
                .font(.pageTitle)
                .lineLimit(2)
                .textSelection(.enabled)
            if !details.isEmpty { Text(details).foregroundStyle(.secondary) }
            HStack(spacing: 16) {
                PeopleButton(meeting: meeting)
                typeMenu
            }
            if let failure = store.failures[meeting.id] { failed(failure) }
            // The capsule shows it, except while it records another meeting.
            if let job, store.recordingFolder != nil {
                HStack(spacing: 12) {
                    JobProgress(label: job)
                    Button("Cancel") { store.cancel(meeting) }.buttonStyle(PillButtonStyle(height: 26))
                }
                .padding(.top, 4)
            }
        }
    }

    private func failed(_ failure: String) -> some View {
        Label(failure, systemImage: "exclamationmark.triangle.fill")
            .foregroundStyle(Theme.warning)
            .lineLimit(3)
            .textSelection(.enabled)
            .padding(.top, 4)
    }

    @ToolbarContentBuilder
    private var toolbar: some ToolbarContent {
        ToolbarItem(placement: .principal) {
            Picker("View", selection: $state.tab) {
                ForEach(DetailState.Tab.allCases) { Text($0.rawValue).tag($0) }
            }
            .pickerStyle(.segmented)
            .labelsHidden()
            .fixedSize()
        }
        ToolbarItem(placement: .primaryAction) {
            Toggle(isOn: Binding(get: { isChatOpen }, set: { isOpen in
                isChatOpen = isOpen
                if isOpen { ui.focusQuestion() }
            })) {
                Label("Ask", systemImage: "bubble.left")
            }
            .toggleStyle(.button)
            .labelStyle(.titleAndIcon)  // a symbol alone would not say that the meeting can be asked
            .help(isChatOpen ? "Close this meeting's chat" : "Ask about this meeting")
        }
        ToolbarItemGroup(placement: .primaryAction) {
            Button(action: copyTab) {
                Label("Copy", systemImage: state.copied ? "checkmark" : "doc.on.doc")
                    .contentTransition(.symbolEffect(.replace))
            }
            .disabled(tabText == nil)
            .help("Copy the \(state.tab.rawValue.lowercased())")
            actions
        }
    }

    private var tabText: String? {
        switch state.tab {
        case .summary: state.files.text("summary.md")
        case .transcript: state.files.text("transcript.md")
        case .notes: state.files.text("notes.md")
        }
    }

    private func copyTab() {
        guard let tabText else { return }
        copy(tabText)
        state.copied = true
        DispatchQueue.main.asyncAfter(deadline: .now() + 1.5) { state.copied = false }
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
                .foregroundStyle(meeting.type == nil ? Theme.accent : Color.secondary)
        }
        // Borderless menus redraw their label in the accent color and lose its weight.
        .menuStyle(.button)
        .buttonStyle(.plain)
        .menuIndicator(.hidden)
        .fixedSize()
        .help("The type of meeting, for questions such as “which planning meetings did I have?”. Rename and merge types in Settings.")
    }

    // MARK: - People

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
    private func unnamedBar(_ turns: [Transcript.Turn]) -> some View {
        let labels = Transcript.speakers(turns).filter { $0.hasPrefix("Them") && shownNames[$0] == nil }
        if !labels.isEmpty && !state.hideUnnamed {
            let text = labels.count == 1 ? "One voice has no name yet:" : "\(labels.count) voices have no name yet:"
            HStack(alignment: .firstTextBaseline, spacing: 10) {
                Image(systemName: "person.crop.circle.badge.questionmark").foregroundStyle(.secondary)
                // Next to the chat one row may not fit: then the voices go under the text.
                ViewThatFits(in: .horizontal) {
                    HStack(spacing: 10) {
                        Text(text).foregroundStyle(.secondary).lineLimit(1)
                        unnamedVoices(labels)
                    }
                    VStack(alignment: .leading, spacing: 8) {
                        Text(text).foregroundStyle(.secondary)
                        HStack(spacing: 10) { unnamedVoices(labels) }
                    }
                    VStack(alignment: .leading, spacing: 8) {
                        Text(text).foregroundStyle(.secondary)
                        unnamedVoices(labels)
                    }
                }
                Spacer(minLength: 0)
                Button {
                    state.hideUnnamed = true
                } label: {
                    Label("Hide", systemImage: "xmark")
                }
                .buttonStyle(IconButtonStyle(size: 22))
                .help("Hide")
            }
            .notice()
            .padding(.bottom, 18)
        }
    }

    private func unnamedVoices(_ labels: [String]) -> some View {
        ForEach(labels, id: \.self) { label in
            SpeakerMenu(label: label, current: nil, suggestion: suggestions[label],
                        attendees: meeting.others,
                        onName: { nameSpeaker($0, $1) }, onOther: { askName($0) }) {
                Text(Self.shortLabel(label)).lineLimit(1).foregroundStyle(Theme.color(forSpeaker: label))
            }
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
        Menu {
            if let summary = state.files.text("summary.md") {
                Button("Copy Summary") { copy(summary) }
            }
            if let transcript = state.files.text("transcript.md") {
                Button("Copy Transcript") { copy(transcript) }
            }
            Divider()
            if job != nil { Button("Cancel Job") { store.cancel(meeting) } }
            Button(meeting.hasSummary ? "Summarize Again" : "Summarize") { store.summarize(meeting) }
                .disabled(job != nil || !meeting.hasTranscript)
            Button("Prepare for Questions") { store.enrich(meeting) }
                .disabled(job != nil || !meeting.hasTranscript || !meeting.hasSummary)
            Button(meeting.hasTranscript ? "Transcribe Again" : "Transcribe") { store.transcribe(meeting) }
                .disabled(job != nil || !meeting.hasAudio)
            Divider()
            Button("Open Folder") { store.openFolder(meeting) }
            Button("Open in VS Code") { store.openInVSCode(meeting) }
            Button("Copy Folder Path") { store.copyFolderPath(meeting) }
            Divider()
            Button("Delete Audio") { store.deleteAudio(meeting) }
                .disabled(job != nil || !meeting.hasAudio || !meeting.hasTranscript)
            Button("Delete Meeting…", role: .destructive) { state.confirmingDelete = true }
                .disabled(job != nil)
        } label: {
            Label("More actions", systemImage: "ellipsis")
        }
        .menuIndicator(.hidden)
        .tint(.primary)
        .help("More actions")
    }

    private var transcribeButtons: some View {
        HStack(spacing: 10) {
            Button("Transcribe", action: transcribe).buttonStyle(PillButtonStyle(height: 36))
            Button("Transcribe & Summarize", action: transcribeAndSummarize)
                .buttonStyle(PillButtonStyle(kind: .primary, height: 36))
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
            if let summary = state.files.text("summary.md") {
                SummaryView(markdown: summary, title: meeting.title, speakers: owners, dues: dues)
            } else if let job {
                working(job)
            } else if meeting.hasTranscript {
                EmptyState(symbol: "sparkles", title: "No summary yet",
                           message: "Claude writes one from the transcript, built around your notes.") {
                    Button("Summarize", action: summarize).buttonStyle(PillButtonStyle(kind: .primary, height: 36))
                }
            } else if meeting.hasAudio {
                EmptyState(symbol: "waveform", title: "Not transcribed yet",
                           message: "The summary is written from the transcript. Transcribing takes a few minutes and runs on this Mac.") {
                    transcribeButtons
                }
            } else {
                EmptyState(symbol: "doc", title: "No summary", message: "This meeting has no audio or transcript.")
            }
        case .transcript:
            if let turns = state.files.turns {
                VStack(alignment: .leading, spacing: 0) {
                    if let glimpse = glimpses[meeting], !glimpse.bars.isEmpty { timeline(glimpse) }
                    unnamedBar(turns)
                    TranscriptView(turns: turns, search: $state.search, names: shownNames,
                                   suggestions: suggestions, attendees: meeting.others, highlighted: state.turn,
                                   onName: { nameSpeaker($0, $1) }, onOther: { askName($0) })
                }
            } else if let job {
                working(job)
            } else if meeting.hasAudio {
                EmptyState(symbol: "waveform", title: "Not transcribed yet",
                           message: "Transcribe when your Mac can spare a few minutes. It runs on this Mac, and nothing leaves it.") {
                    transcribeButtons
                }
            } else {
                EmptyState(symbol: "text.alignleft", title: "No transcript", message: "This meeting has no audio to transcribe.")
            }
        case .notes:
            let notes = Self.notes(state.files.text("notes.md") ?? "")
            if !notes.isEmpty {
                notesView(notes)
            } else {
                EmptyState(symbol: "note.text", title: "No notes",
                           message: "Notes typed while recording show up here, stamped with the time.")
            }
        }
    }

    private func working(_ job: String) -> some View {
        WorkingView(status: job, duration: meeting.duration, isTranscribed: meeting.hasTranscript)
    }

    /// The due dates in summary.json, which tell one from other words in parentheses. nil for a
    /// free-form summary, which has no such file.
    private var dues: Set<String>? {
        guard let text = state.files.text("summary.json"),
              let file = try? JSONSerialization.jsonObject(with: Data(text.utf8)) as? [String: Any],
              let items = file["action_items"] as? [[String: Any]] else { return nil }
        return Set(items.compactMap { $0["due"] as? String })
    }

    /// A name or label as the summary writes it → its transcript label.
    private var owners: [String: String] {
        var labels = ["Me": "You", "You": "You"]
        for (label, name) in shownNames { labels[name] = label }
        return labels
    }

    /// Who spoke when. A click opens that moment.
    private func timeline(_ glimpse: Glimpse) -> some View {
        GeometryReader { space in
            VoiceStrip(bars: glimpse.bars, barWidth: 3, gap: 2.5)
                .contentShape(Rectangle())
                .onTapGesture { point in
                    state.show(ms: Int(Double(point.x / max(1, space.size.width)) * glimpse.seconds * 1000))
                }
        }
        .frame(height: 52)
        .padding(.bottom, 22)
        .help("Who spoke when. Click to read that moment.")
    }

    private struct TimedNote {
        let time: String?
        var text: String
    }

    /// notes.md, read as the backend does (`formats/notes_md.py`): a "- [00:12:40] text" line
    /// starts a note, and any other line goes on with the one before it.
    private static func notes(_ markdown: String) -> [TimedNote] {
        var notes: [TimedNote] = []
        for line in markdown.components(separatedBy: .newlines) where !line.hasPrefix("# Notes — ") {
            if let match = line.firstMatch(of: #/^- \[(\d+:\d\d:\d\d)\] /#) {
                notes.append(TimedNote(time: String(match.1), text: String(line[match.range.upperBound...])))
            } else if !notes.isEmpty {
                notes[notes.count - 1].text += "\n" + line
            } else if !line.isEmpty {
                notes.append(TimedNote(time: nil, text: line))
            }
        }
        return notes.map { TimedNote(time: $0.time, text: $0.text.trimmingCharacters(in: .newlines)) }
    }

    private func notesView(_ notes: [TimedNote]) -> some View {
        VStack(alignment: .leading, spacing: 2) {
            ForEach(Array(notes.enumerated()), id: \.offset) { _, note in
                HStack(alignment: .firstTextBaseline, spacing: 14) {
                    if let time = note.time {
                        Button {
                            if let seconds = Transcript.seconds(time) { state.show(ms: seconds * 1000) }
                        } label: {
                            TimeChip(time: shortTime(time))
                        }
                        .buttonStyle(.plain)
                        .disabled(!meeting.hasTranscript)
                        .help("Read what was being said")
                    }
                    Text(note.text).font(.reading).lineSpacing(3).textSelection(.enabled)
                }
                .padding(.vertical, 6)
            }
        }
    }

    private func copy(_ text: String) {
        NSPasteboard.general.clearContents()
        NSPasteboard.general.setString(text, forType: .string)
    }
}

/// transcript.md rendered as a conversation, one block per turn. The merge
/// already joins a speaker's lines across short pauses, so two turns in a row
/// by the same speaker mean a long pause: they stay apart, each with its time.
struct TranscriptView: View {
    let turns: [Transcript.Turn]
    @Binding var search: String
    /// Label → the name shown instead of it (speakers.json).
    var names: [String: String] = [:]
    var suggestions: [String: String] = [:]
    var attendees: [String] = []
    /// The id of the turn a citation points to.
    var highlighted: Int?
    var onName: (String, String) -> Void = { _, _ in }
    var onOther: (String) -> Void = { _ in }

    var body: some View {
        let query = search.trimmingCharacters(in: .whitespaces)
        let shown = query.isEmpty ? turns : turns.filter { $0.text.localizedCaseInsensitiveContains(query) }
        VStack(alignment: .leading, spacing: 14) {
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
                .padding(.horizontal, 12)
                .frame(height: 30)
                .background(Theme.fill, in: Capsule())
                .frame(maxWidth: 280)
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
            LazyVStack(alignment: .leading, spacing: 4) {
                ForEach(shown) { turn in
                    turnView(turn)
                }
            }
        }
    }

    private func turnView(_ turn: Transcript.Turn) -> some View {
        let color = Theme.color(forSpeaker: turn.speaker)
        let isHit = turn.id == highlighted
        // No highlight under the pointer: a click on a line does nothing.
        return HStack(alignment: .top, spacing: 12) {
            Avatar(label: turn.speaker, name: names[turn.speaker])
            VStack(alignment: .leading, spacing: 3) {
                HStack(spacing: 8) {
                    if turn.speaker.hasPrefix("Them") {
                        // Click a remote voice to say who it is.
                        SpeakerMenu(label: turn.speaker, current: names[turn.speaker],
                                    suggestion: suggestions[turn.speaker], attendees: attendees,
                                    onName: onName, onOther: onOther) {
                            Text(names[turn.speaker] ?? turn.speaker).fontWeight(.semibold).foregroundStyle(color)
                        }
                    } else {
                        Text(turn.speaker).fontWeight(.semibold).foregroundStyle(color)
                    }
                    Text(shortTime(turn.time)).font(.detail.monospacedDigit()).foregroundStyle(.secondary)
                }
                Text(turn.text)
                    .font(.reading)
                    .lineSpacing(4)
                    .textSelection(.enabled)
                    .frame(maxWidth: .infinity, alignment: .leading)
            }
        }
        .padding(.horizontal, 12)
        .padding(.vertical, 9)
        .background(isHit ? Theme.selection : .clear, in: RoundedRectangle(cornerRadius: 12))
        .padding(.horizontal, -12)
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
        .menuStyle(.button)
        .buttonStyle(.plain)
        .menuIndicator(.hidden)
        .fixedSize()
        .help("Who is this?")
    }
}

private final class PeopleState: ObservableObject {
    @Published var isEditing = false
    @Published var yourName = ""
    /// Everyone else, comma-separated.
    @Published var others = ""
}

/// Who took part, as typed by the user: the summary and voice separation use it.
struct PeopleButton: View {
    @EnvironmentObject private var store: MeetingStore
    @EnvironmentObject private var preferences: Preferences
    @StateObject private var state = PeopleState()
    let meeting: Meeting

    var body: some View {
        Button {
            state.yourName = preferences.yourName
            state.others = meeting.others.joined(separator: ", ")
            state.isEditing = true
        } label: {
            Label(meeting.others.isEmpty ? "Add who took part" : meeting.others.joined(separator: ", "),
                  systemImage: "person.2")
                .foregroundStyle(meeting.others.isEmpty ? Theme.accent : Color.secondary)
                .lineLimit(1)
        }
        .buttonStyle(.plain)
        .help("Names help tell the voices apart and name them in the transcript and summary")
        .popover(isPresented: $state.isEditing, arrowEdge: .bottom) {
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
                    Button("Cancel") { state.isEditing = false }
                    Button("Save") {
                        preferences.yourName = state.yourName.trimmingCharacters(in: .whitespaces)
                        store.setAttendees(meeting, others: state.others.components(separatedBy: ","))
                        state.isEditing = false
                    }
                    .keyboardShortcut(.defaultAction)
                }
            }
            .padding(16)
        }
    }
}
