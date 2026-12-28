import SwiftUI

/// The one control that floats over every page, always in the same place. It records and
/// asks; while recording it is the timer, the levels and the note field, except in Ask, which
/// keeps the question; on a meeting with a running job it is the progress.
struct CapsuleBar: View {
    @EnvironmentObject private var session: MeetingSession
    @EnvironmentObject private var store: MeetingStore
    @EnvironmentObject private var chats: ChatStore
    @EnvironmentObject private var preferences: Preferences
    @ObservedObject var ui: ViewState
    @FocusState private var focused: Field?

    fileprivate enum Field { case note, question }
    private enum Shape: Equatable { case recording, working, asking }

    /// The meeting on screen.
    private var meeting: Meeting? {
        guard case .meeting(let id) = ui.selection else { return nil }
        return store.meetings.first { $0.id == id }
    }

    private var job: (meeting: Meeting, status: String)? {
        meeting.flatMap { meeting in store.jobs[meeting.id].map { (meeting, $0) } }
    }

    /// The recording's own page, which has a glow there instead.
    private var isRecorderOpen: Bool { session.isRecording && meeting?.id == store.recordingFolder }

    private var shape: Shape { session.isRecording ? .recording : job != nil ? .working : .asking }

    var body: some View {
        HStack(spacing: 12) {
            recordButton
            if case .recording(let since) = session.state {
                RecordingClock(since: since).font(.system(size: 17, weight: .semibold))
                if ui.selection == .chats {
                    Divider().frame(height: 24)
                    asking
                } else {
                    recording
                }
            } else if let job {
                working(job.meeting, job.status)
            } else {
                asking
            }
        }
        .padding(8)
        .frame(minHeight: 58)
        .frame(maxWidth: shape == .working ? 440 : 620)
        .glass(cornerRadius: 29)
        .motion(Motion.morph, value: shape)
        .padding(.bottom, 20)
        // In the space under the capsule, which stays where it is on every page.
        .overlay(alignment: .bottom) {
            if let usage = conversation?.usage {
                UsageLine(usage: usage).padding(.horizontal, 26).padding(.bottom, 3)
            }
        }
        .padding(.horizontal, 24)
        .frame(maxWidth: .infinity)
        // The page fades out before it reaches the capsule, so no line is cut by its edge.
        .background(alignment: .bottom) {
            if !isRecorderOpen {
                let page = Color(nsColor: .textBackgroundColor)
                LinearGradient(colors: [page.opacity(0), page.opacity(0.9), page], startPoint: .top, endPoint: .bottom)
                    .frame(height: 120)
                    .allowsHitTesting(false)
            }
        }
        .onChange(of: session.isRecording) {
            // Once the field is there.
            if session.isRecording { DispatchQueue.main.async { focused = .note } }
        }
    }

    // MARK: - Record

    private var recordButton: some View {
        // A word where recording is the point of the page, a dot where asking is.
        let isWide = ui.selection != .chats && (session.isRecording || job == nil)
        return Button {
            if session.isRecording {
                session.stop()
            } else {
                Task { await session.start() }
            }
        } label: {
            HStack(spacing: 9) {
                RecordGlyph(isRecording: session.isRecording)
                if isWide { Text(session.isRecording ? "Stop" : "Record") }
            }
            .frame(minWidth: isWide ? nil : 7)
        }
        .buttonStyle(PillButtonStyle(kind: .recording, height: 42))
        .keyboardShortcut(session.isRecording ? KeyEquivalent(".") : .return, modifiers: .command)
        .help(session.isRecording ? "Stop recording (⌘.)" : "Record a meeting (⌘↩)")
        .accessibilityLabel(session.isRecording ? "Stop recording" : "Start recording")
    }

    @ViewBuilder
    private var recording: some View {
        LiveWave().frame(width: 112, height: 38)
        Divider().frame(height: 24)
        DraftField(prompt: "Add a note", draft: session.draft, onSubmit: addNote)
            .focused($focused, equals: .note)
        if !preferences.discreet {
            Button { MiniRecorder.shared.show() } label: {
                Label("Float over other apps", systemImage: "pip.enter")
            }
            .buttonStyle(IconButtonStyle(size: 40))
            .help("Float over other apps")
        }
    }

    private func addNote() {
        session.addDraft()
        focused = .note
    }

    // MARK: - Work

    @ViewBuilder
    private func working(_ meeting: Meeting, _ status: String) -> some View {
        let step = JobStep(status: status)
        ProgressRing(fraction: step?.progress(status), size: 36)
        VStack(alignment: .leading, spacing: 1) {
            Text(step.map { $0.names[$0.index] } ?? status).font(.system(size: 14, weight: .semibold))
            if let step {
                Text("Step \(step.index + 1) of \(step.names.count)").font(.detail).foregroundStyle(.secondary)
            }
        }
        .lineLimit(1)
        .help(status)
        Spacer(minLength: 0)
        Button("Cancel") { store.cancel(meeting) }
            .buttonStyle(PillButtonStyle(height: 42))
    }

    // MARK: - Ask

    /// In Chats the open conversation goes on; everywhere else a new one starts.
    private var conversation: Conversation? {
        guard ui.selection == .chats else { return nil }
        return chats.conversations.first { $0.id == ui.conversation }
    }

    private var question: Draft { ui.selection == .chats ? ui.followUp : ui.question }

    private var asking: some View {
        AskField(draft: question, prompt: conversation == nil ? "Ask anything about your meetings" : "Ask a follow-up",
                 focus: $focused, onAsk: ask,
                 onStop: conversation.flatMap { open in open.isAnswering ? { chats.stop(open.id) } : nil })
    }

    private func ask() {
        // `ask` decides whether it can be asked: this view may still be the one of an earlier
        // update, from when the answer was being written.
        if let id = chats.ask(question.text, in: conversation?.id) {
            question.text = ""
            ui.conversation = id
            ui.selection = .chats
            return
        }
        // Enter selects the whole field, so the next letter would erase what is there.
        DispatchQueue.main.async {
            (NSApp.keyWindow?.firstResponder as? NSTextView)?.moveToEndOfDocument(nil)
        }
    }
}

/// A plain field for a draft, as tall as its text for a few lines.
struct DraftField: View {
    let prompt: String
    @ObservedObject var draft: Draft
    let onSubmit: () -> Void

    var body: some View {
        TextField(prompt, text: $draft.text, axis: .vertical)
            .lineLimit(1...5)
            .textFieldStyle(.plain)
            .font(.reading)
            .onSubmit(onSubmit)
    }
}

/// The question, and the button that asks it or stops the answer being written.
private struct AskField: View {
    @ObservedObject var draft: Draft
    let prompt: String
    let focus: FocusState<CapsuleBar.Field?>.Binding
    let onAsk: () -> Void
    /// nil when nothing is being answered.
    let onStop: (() -> Void)?

    var body: some View {
        let isEmpty = draft.text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
        DraftField(prompt: prompt, draft: draft, onSubmit: onAsk)
            .focused(focus, equals: .question)
        if let onStop {
            Button(action: onStop) {
                Label("Stop answering", systemImage: "stop.fill")
            }
            .buttonStyle(IconButtonStyle(size: 42, fill: Theme.fillStrong, tint: .primary))
            // No Esc: it also closes a suggestion or the accents menu while typing.
            .help("Stop answering")
        } else {
            Button(action: onAsk) {
                Label("Ask", systemImage: "arrow.up")
            }
            .buttonStyle(IconButtonStyle(size: 42, fill: isEmpty ? Theme.fillStrong : Theme.accent,
                                         tint: isEmpty ? .secondary : Theme.onFill))
            .disabled(isEmpty)
            .help("Ask (Enter)")
        }
    }
}
