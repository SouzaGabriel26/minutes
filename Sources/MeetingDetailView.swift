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
                    .padding(24)
                    .frame(maxWidth: 820, alignment: .leading)
                    .frame(maxWidth: .infinity)
            }
        }
        .navigationTitle(meeting.title)
        .confirmationDialog("Move “\(meeting.title)” to the Trash?", isPresented: $state.confirmingDelete) {
            Button("Move to Trash", role: .destructive) {
                store.delete(meeting)
                onDeleted()
            }
        }
    }

    // MARK: - Header

    private var header: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack(alignment: .firstTextBaseline) {
                VStack(alignment: .leading, spacing: 2) {
                    Text(meeting.title).font(.title2.bold()).lineLimit(1)
                    if let date = meeting.startedAt {
                        Text(date.formatted(date: .complete, time: .shortened))
                            .font(.callout).foregroundStyle(.secondary)
                    }
                }
                Spacer()
                actions
            }
            if let job {
                HStack(spacing: 6) {
                    ProgressView().controlSize(.small)
                    Text(job).foregroundStyle(.secondary)
                }
                .font(.callout)
            } else if let failure = store.failures[meeting.id] {
                Label(failure, systemImage: "exclamationmark.triangle.fill")
                    .font(.callout).foregroundStyle(.orange).lineLimit(3)
            }
            Picker("View", selection: $state.tab) {
                ForEach(DetailState.Tab.allCases) { Text($0.rawValue).tag($0) }
            }
            .pickerStyle(.segmented)
            .labelsHidden()
            .frame(maxWidth: 360)
        }
        .padding(16)
    }

    private var actions: some View {
        HStack(spacing: 8) {
            if isRecording {
                EmptyView()
            } else if job != nil {
                Button("Cancel") { store.cancel(meeting) }
            } else if !meeting.hasTranscript && meeting.hasAudio {
                Button("Transcribe") { store.transcribe(meeting) }
                Button("Transcribe & Summarize") {
                    store.transcribe(meeting, thenSummarize: true)
                    state.tab = .summary
                }
                .buttonStyle(.borderedProminent)
            } else if meeting.hasTranscript && !meeting.hasSummary {
                Button("Summarize") {
                    store.summarize(meeting)
                    state.tab = .summary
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
        }
    }

    // MARK: - Content

    @ViewBuilder
    private var content: some View {
        switch state.tab {
        case .summary:
            if let summary = meeting.text("summary.md") {
                MarkdownView(markdown: summary)
            } else {
                empty(meeting.hasTranscript
                      ? "No summary yet. Click Summarize to have Claude write one around your notes."
                      : "The summary is available once the meeting is transcribed.")
            }
        case .transcript:
            if let transcript = meeting.text("transcript.md") {
                TranscriptView(markdown: transcript, search: $state.search)
            } else {
                empty(isRecording ? "This meeting is still recording."
                      : job ?? (meeting.hasAudio ? "Not transcribed yet. Click Transcribe when your Mac can spare a few minutes."
                      : "No transcript yet."))
            }
        case .notes:
            let notes = meeting.text("notes.md").map(MarkdownView.parse) ?? []
            if notes.contains(where: { if case .bullet = $0 { return true } else { return false } }) {
                MarkdownView(markdown: meeting.text("notes.md") ?? "")
            } else {
                empty("No notes were taken in this meeting.")
            }
        }
    }

    private func empty(_ message: String) -> some View {
        Text(message)
            .foregroundStyle(.secondary)
            .frame(maxWidth: .infinity, minHeight: 200)
    }

    private func copy(_ text: String) {
        NSPasteboard.general.clearContents()
        NSPasteboard.general.setString(text, forType: .string)
    }
}

/// transcript.md rendered as a conversation: time, speaker, text.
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
        VStack(alignment: .leading, spacing: 14) {
            TextField("Search transcript", text: $search)
                .textFieldStyle(.roundedBorder)
                .frame(maxWidth: 320)
            if shown.isEmpty {
                Text(query.isEmpty ? "The transcript is empty." : "No matches.").foregroundStyle(.secondary)
            }
            ForEach(shown) { turn in
                HStack(alignment: .firstTextBaseline, spacing: 12) {
                    Text(turn.time)
                        .font(.caption.monospacedDigit())
                        .foregroundStyle(.secondary)
                        .frame(width: 58, alignment: .leading)
                    Text(turn.speaker)
                        .font(.caption.bold())
                        .foregroundStyle(turn.speaker == "Me" ? Color.blue : Color.orange)
                        .frame(width: 40, alignment: .leading)
                    Text(turn.text)
                        .textSelection(.enabled)
                        .frame(maxWidth: .infinity, alignment: .leading)
                }
            }
        }
    }

    /// Lines look like: **[00:01:44] Me:** text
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
