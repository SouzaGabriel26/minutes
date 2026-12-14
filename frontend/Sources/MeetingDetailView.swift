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

    init(tab: Tab) {
        self.tab = tab
    }
}

/// One meeting: header with actions, then its summary, transcript or notes.
struct MeetingDetailView: View {
    @EnvironmentObject private var store: MeetingStore
    @EnvironmentObject private var preferences: Preferences
    @StateObject private var state: DetailState
    let meeting: Meeting
    let onDeleted: () -> Void

    init(meeting: Meeting, onDeleted: @escaping () -> Void) {
        self.meeting = meeting
        self.onDeleted = onDeleted
        _state = StateObject(wrappedValue: DetailState(tab: meeting.hasSummary ? .summary : .transcript))
    }

    private var job: String? { store.jobs[meeting.id] }
    private var isRecording: Bool { store.recordingFolder == meeting.id }

    var body: some View {
        VStack(spacing: 0) {
            header
            Divider()
            ScrollView {
                content
                    .padding(.horizontal, 28)
                    .padding(.vertical, 22)
                    .frame(maxWidth: 820, alignment: .leading)
                    .frame(maxWidth: .infinity)
            }
        }
        // The window title shows in the Dock menu and Mission Control.
        .navigationTitle(preferences.discreet ? "Minutes" : meeting.title)
        .confirmationDialog("Move “\(meeting.title)” to the Trash?", isPresented: $state.confirmingDelete) {
            Button("Move to Trash", role: .destructive) {
                store.delete(meeting)
                onDeleted()
            }
        }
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
            Picker("View", selection: $state.tab.animation(.easeInOut(duration: 0.15))) {
                ForEach(DetailState.Tab.allCases) { Text($0.rawValue).tag($0) }
            }
            .pickerStyle(.segmented)
            .labelsHidden()
            .fixedSize()
        }
        .padding(.horizontal, 20)
        .padding(.vertical, 16)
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
                TranscriptView(markdown: transcript, search: $state.search)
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
                    Text(turn.speaker).font(.callout.bold()).foregroundStyle(color)
                    Text(turn.time).font(.caption.monospacedDigit()).foregroundStyle(.tertiary)
                }
                Text(turn.text)
                    .lineSpacing(3)
                    .textSelection(.enabled)
                    .frame(maxWidth: .infinity, alignment: .leading)
            }
        }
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
