import SwiftUI

final class MeetingChatState: ObservableObject {
    @Published var confirmingDelete = false
}

/// The chat inside a meeting, next to its summary, transcript and notes. It is Ask's
/// conversation view, but the server reads only this meeting for it. Next to the page it has
/// its own question field; over the whole page, the capsule is right under it and asks.
struct MeetingChatView: View {
    @EnvironmentObject private var chats: ChatStore
    @EnvironmentObject private var store: MeetingStore
    @EnvironmentObject private var search: SearchUpdater  // `reasonNotToAsk` changes with it
    @StateObject private var state = MeetingChatState()
    let meeting: Meeting
    let ui: ViewState
    /// Over the whole page, which can't show its job or its failure then.
    let isCovering: Bool
    let onClose: () -> Void

    /// Of a page this wide. All of it when the transcript would be left too narrow to read,
    /// as in the smallest window.
    static func width(in page: CGFloat) -> CGFloat {
        page < 660 ? page : min(max(page * 0.42, 310), 420)
    }

    var body: some View {
        let conversation = chats.conversation(in: meeting)
        let reason = store.reasonNotToAsk(meeting)
        VStack(spacing: 0) {
            header(conversation)
            if let reason, conversation?.isAnswering != true {
                notReady(reason)
            } else if isCovering, let job = store.jobs[meeting.id] {
                HStack(spacing: 12) {
                    JobProgress(label: job)
                    Spacer(minLength: 0)
                    Button("Cancel") { store.cancel(meeting) }.buttonStyle(PillButtonStyle(height: 26))
                }
                .padding(.horizontal, 20)
                .padding(.bottom, 12)
            }
            if isCovering, let failure = store.failures[meeting.id] {
                Label(failure, systemImage: "exclamationmark.triangle.fill")
                    .foregroundStyle(Theme.warning)
                    .lineLimit(3)
                    .textSelection(.enabled)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(.horizontal, 20)
                    .padding(.bottom, 12)
            }
            if let conversation {
                ConversationView(conversation: conversation, ui: ui, clearance: clearance)
                    .id(conversation.id)
            } else if reason == nil {
                start
            } else {
                Spacer(minLength: 0)
            }
            // An answer being written keeps its Stop button.
            if !isCovering, reason == nil || conversation?.isAnswering == true {
                MeetingQuestion(ui: ui, meeting: meeting, conversation: conversation)
            }
        }
        .background(Color(nsColor: .textBackgroundColor))
        // Not a Divider, which is horizontal outside a stack.
        .overlay(alignment: .leading) { Rectangle().fill(.separator).frame(width: 1) }
        .confirmationDialog("Delete this meeting's chat?", isPresented: $state.confirmingDelete) {
            Button("Delete", role: .destructive) {
                if let conversation { chats.delete(conversation.id) }
            }
        } message: {
            Text("It can't be recovered. The meeting is not touched.")
        }
    }

    /// Under what scrolls: the capsule, or nothing when the field has its own place.
    private var clearance: CGFloat { isCovering ? Theme.capsuleClearance : 20 }

    private func header(_ conversation: Conversation?) -> some View {
        HStack(spacing: 4) {
            Text("Ask this meeting").font(.sectionTitle).lineLimit(1)
            Spacer()
            if conversation != nil {
                Button { state.confirmingDelete = true } label: {
                    Label("Delete this chat", systemImage: "trash")
                }
                .help("Delete this chat")
            }
            Button(action: onClose) {
                Label("Close the chat", systemImage: "xmark")
            }
            .help("Close the chat")
        }
        .buttonStyle(IconButtonStyle(size: 28))
        .padding(.leading, 20)
        .padding(.trailing, 12)
        .padding(.vertical, 12)
    }

    private var start: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 20) {
                Text("Answers come only from this meeting, and show where each thing was said.")
                    .font(.reading)
                    .foregroundStyle(.secondary)
                    .lineSpacing(3)
                    .fixedSize(horizontal: false, vertical: true)
                ExampleQuestions(questions: ["What was decided?", "What did I say I would do?", "What was left open?"]) {
                    ui.question(in: meeting).text = $0
                    ui.focusQuestion()
                }
            }
            .frame(maxWidth: Theme.pageWidth, alignment: .leading)
            .padding(.horizontal, 20)
            .padding(.top, 4)
            .padding(.bottom, clearance)
            .frame(maxWidth: .infinity)
        }
    }

    /// Why this meeting can't be asked about, and what to do.
    private func notReady(_ reason: String) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            Text(reason)
                .foregroundStyle(.secondary)
                .fixedSize(horizontal: false, vertical: true)  // or it is cut to one line
            // No field shows it until it can be asked: next to the page there is none, and
            // over it the capsule has the job.
            if !isCovering || store.jobs[meeting.id] != nil, !ui.question(in: meeting).text.isEmpty {
                Text("Your question is kept for then.").foregroundStyle(.secondary)
            }
            if let job = store.jobs[meeting.id] {
                JobProgress(label: job)
            } else if meeting.hasTranscript {
                Button {
                    store.summarize(meeting)
                } label: {
                    Label(meeting.hasSummary ? "Summarize Again" : "Summarize", systemImage: "sparkles")
                }
                .buttonStyle(PillButtonStyle(kind: .primary))
            } else if meeting.hasAudio {
                Button("Transcribe & Summarize") { store.transcribe(meeting, thenSummarize: true) }
                    .buttonStyle(PillButtonStyle(kind: .primary))
            }
        }
        .notice()
        .padding(.horizontal, 20)
        .padding(.bottom, 12)
    }
}

/// Asks this meeting, from the bottom of its chat.
private struct MeetingQuestion: View {
    private enum Field { case question }

    @EnvironmentObject private var chats: ChatStore
    @ObservedObject var ui: ViewState
    let meeting: Meeting
    let conversation: Conversation?
    @FocusState private var focused: Field?

    var body: some View {
        VStack(spacing: 8) {
            HStack(alignment: .bottom, spacing: 8) {
                AskField(draft: ui.question(in: meeting),
                         prompt: conversation == nil ? "Ask this meeting" : "Ask a follow-up",
                         focus: $focused, field: .question, buttonSize: 32, onAsk: ask,
                         onStop: conversation.flatMap { open in open.isAnswering ? { chats.stop(open.id) } : nil })
                    .frame(minHeight: 32)
            }
            .padding(.leading, 16)
            .padding([.trailing, .vertical], 6)
            .background(Theme.fill, in: RoundedRectangle(cornerRadius: 22, style: .continuous))
            if let usage = conversation?.usage {
                UsageLine(usage: usage, showsBar: false).padding(.horizontal, 6)
            }
        }
        .padding(.horizontal, 16)
        .padding(.top, 8)
        .padding(.bottom, conversation?.usage == nil ? 20 : 12)
        .onAppear {
            // The chat was opened to ask, not left open from another meeting.
            if Date.now.timeIntervalSince(ui.questionFocus) < 1 { focus() }
        }
        .onChange(of: ui.questionFocus) { focus() }
    }

    private func focus() {
        DispatchQueue.main.async {
            focused = .question
            moveToEndOfField()
        }
    }

    private func ask() {
        let question = ui.question(in: meeting)
        if chats.ask(question.text, inside: meeting) {
            question.text = ""
        } else {
            moveToEndOfField()
        }
    }
}
