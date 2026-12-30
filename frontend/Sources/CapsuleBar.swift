import SwiftUI

/// The one control that floats at the bottom of every page. It records and
/// asks: the open meeting on its page, every meeting anywhere else. While recording it is the
/// timer, the levels and the note field; on a meeting with a running job it is the progress.
/// Where a chat is open, it keeps the question instead, unless the chat has its own field:
/// next to a meeting's page, the capsule stays under the page and only records.
struct CapsuleBar: View {
    @EnvironmentObject private var session: MeetingSession
    @EnvironmentObject private var store: MeetingStore
    @EnvironmentObject private var chats: ChatStore
    @EnvironmentObject private var search: SearchUpdater  // decides if a meeting can be asked about
    @EnvironmentObject private var preferences: Preferences
    @ObservedObject var ui: ViewState
    /// How wide the page under it is, the chat next to a meeting included.
    let width: CGFloat
    @FocusState private var focused: Field?

    fileprivate enum Field { case note, question }
    private enum Shape: Equatable { case recording, working, asking, small }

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

    /// The meeting that a question is about. nil when it is about every meeting.
    private var asked: Meeting? { isRecorderOpen ? nil : meeting }

    /// Taken by the chat next to the meeting's page, which has the question field.
    private var chatWidth: CGFloat {
        guard asked != nil, ui.isMeetingChatOpen else { return 0 }
        let chat = MeetingChatView.width(in: width)
        return chat < width ? chat : 0
    }

    private var isBesideChat: Bool { chatWidth > 0 }

    /// Whether the note field, and then the levels, fit next to Stop and the clock.
    private var hasRoomForNotes: Bool { !isBesideChat || width - chatWidth >= 440 }
    private var hasRoomForLevels: Bool { !isBesideChat || width - chatWidth >= 560 }

    /// A chat is on screen and can be asked, which is then what the capsule is for.
    private var isChatting: Bool {
        if ui.selection == .chats { return true }
        guard let asked, ui.isMeetingChatOpen, !isBesideChat else { return false }
        // An answer being written keeps its Stop button.
        return store.reasonNotToAsk(asked) == nil || conversation?.isAnswering == true
    }

    private var shape: Shape {
        if session.isRecording { return hasRoomForNotes ? .recording : .small }
        if job != nil && !isChatting { return .working }
        return isBesideChat ? .small : .asking
    }

    var body: some View {
        HStack(spacing: 12) {
            recordButton
            if case .recording(let since) = session.state {
                RecordingClock(since: since).font(.system(size: 17, weight: .semibold))
                if isChatting {
                    Divider().frame(height: 24)
                    asking
                } else if shape == .recording {
                    recording
                }
            } else if let job, !isChatting {
                working(job.meeting, job.status)
            } else if !isBesideChat {
                asking
            }
        }
        .padding(8)
        .frame(minHeight: 58)
        .frame(maxWidth: shape == .small ? nil : shape == .working ? 440 : 620)
        .glass(cornerRadius: 29)
        .motion(Motion.morph, value: shape)
        .padding(.bottom, 20)
        // In the space under the capsule, which stays where it is on every page.
        .overlay(alignment: .bottom) {
            if isChatting, let usage = conversation?.usage {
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
        .padding(.trailing, chatWidth)
        .onChange(of: session.isRecording) {
            // Once the field is there.
            if session.isRecording { DispatchQueue.main.async { focused = .note } }
        }
        .onChange(of: ui.questionFocus) {
            guard !isBesideChat else { return }  // the chat has the field
            DispatchQueue.main.async {
                focused = .question
                moveToEndOfField()
            }
        }
    }

    // MARK: - Record

    private var recordButton: some View {
        // A word where recording is the point of the page, a dot where asking is.
        let isWide = !isChatting && (session.isRecording || job == nil)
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
        if hasRoomForLevels { LiveWave().frame(width: 112, height: 38) }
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

    /// The one that a question goes on with: the meeting's own, or the one open in Ask.
    /// Anywhere else a new one starts.
    private var conversation: Conversation? {
        if let asked { return chats.conversation(in: asked) }
        guard ui.selection == .chats else { return nil }
        return chats.conversations.first { $0.id == ui.conversation }
    }

    private var question: Draft {
        if let asked { return ui.question(in: asked) }
        return ui.selection == .chats ? ui.followUp : ui.question
    }

    private var prompt: String {
        if isChatting && conversation != nil {
            return asked == nil ? "Ask a follow-up" : "Follow up on this meeting"
        }
        return asked == nil ? "Ask anything about your meetings" : "Ask about this meeting"
    }

    private var asking: some View {
        AskField(draft: question, prompt: prompt, focus: $focused, field: .question, onAsk: ask,
                 onStop: conversation.flatMap { open in open.isAnswering ? { chats.stop(open.id) } : nil })
    }

    private func ask() {
        // The chats decide whether it can be asked: this view may still be the one of an
        // earlier update, from when the answer was being written.
        if let asked {
            guard !question.text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else { return }
            // Also when it can't be asked: the chat says why, and what to do.
            let wasOpen = ui.isMeetingChatOpen
            ui.isMeetingChatOpen = true
            // What comes next is typed there.
            if !wasOpen { ui.focusQuestion() }
            if store.reasonNotToAsk(asked) == nil, chats.ask(question.text, inside: asked) {
                question.text = ""
                return
            }
        } else if let id = chats.ask(question.text, in: conversation?.id) {
            question.text = ""
            ui.conversation = id
            ui.selection = .chats
            return
        }
        moveToEndOfField()
    }
}

/// Enter and focus select the whole field, so the next letter would erase what is there.
@MainActor
func moveToEndOfField() {
    DispatchQueue.main.async {
        (NSApp.keyWindow?.firstResponder as? NSTextView)?.moveToEndOfDocument(nil)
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
struct AskField<Field: Hashable>: View {
    @ObservedObject var draft: Draft
    let prompt: String
    let focus: FocusState<Field?>.Binding
    let field: Field
    var buttonSize: CGFloat = 42
    let onAsk: () -> Void
    /// nil when nothing is being answered.
    let onStop: (() -> Void)?

    var body: some View {
        let isEmpty = draft.text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
        DraftField(prompt: prompt, draft: draft, onSubmit: onAsk)
            .focused(focus, equals: field)
        if let onStop {
            Button(action: onStop) {
                Label("Stop answering", systemImage: "stop.fill")
            }
            .buttonStyle(IconButtonStyle(size: buttonSize, fill: Theme.fillStrong, tint: .primary))
            // No Esc: it also closes a suggestion or the accents menu while typing.
            .help("Stop answering")
        } else {
            Button(action: onAsk) {
                Label("Ask", systemImage: "arrow.up")
            }
            .buttonStyle(IconButtonStyle(size: buttonSize, fill: isEmpty ? Theme.fillStrong : Theme.accent,
                                         tint: isEmpty ? .secondary : Theme.onFill))
            .disabled(isEmpty)
            .help("Ask (Enter)")
        }
    }
}
