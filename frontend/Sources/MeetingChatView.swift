import SwiftUI

final class MeetingChatState: ObservableObject {
    @Published var confirmingDelete = false
}

/// The chat inside a meeting, next to its summary, transcript and notes. It is Ask's
/// conversation view, but the server reads only this meeting for it. The question is typed
/// in the capsule, as everywhere.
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
                ConversationView(conversation: conversation, ui: ui)
                    .id(conversation.id)
            } else if reason == nil {
                start
            } else {
                Spacer(minLength: 0)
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
            .padding(.bottom, Theme.capsuleClearance)
            .frame(maxWidth: .infinity)
        }
    }

    /// Why this meeting can't be asked about, and what to do.
    private func notReady(_ reason: String) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            Text(reason)
                .foregroundStyle(.secondary)
                .fixedSize(horizontal: false, vertical: true)  // or it is cut to one line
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
