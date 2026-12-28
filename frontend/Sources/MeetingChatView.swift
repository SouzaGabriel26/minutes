import SwiftUI

final class MeetingChatState: ObservableObject {
    @Published var question: String
    @Published var confirmingDelete = false

    init(question: String) { self.question = question }
}

/// The chat inside a meeting, next to its summary, transcript and notes. It is the home
/// chat's conversation view, but the server reads only this meeting for it.
struct MeetingChatView: View {
    @EnvironmentObject private var chats: ChatStore
    @EnvironmentObject private var store: MeetingStore
    @EnvironmentObject private var search: SearchUpdater
    @StateObject private var state: MeetingChatState
    let meeting: Meeting
    let ui: ViewState
    let onClose: () -> Void

    init(meeting: Meeting, ui: ViewState, onClose: @escaping () -> Void) {
        self.meeting = meeting
        self.ui = ui
        self.onClose = onClose
        _state = StateObject(wrappedValue: MeetingChatState(question: ui.meetingQuestions[meeting.id] ?? ""))
    }

    /// Of a page this wide. All of it when the transcript would be left too narrow to read,
    /// as in the smallest window.
    static func width(in page: CGFloat) -> CGFloat {
        page < 660 ? page : min(max(page * 0.42, 310), 420)
    }

    var body: some View {
        let conversation = chats.conversation(in: meeting)
        VStack(spacing: 0) {
            header(conversation)
            Divider()
            if let conversation {
                ConversationView(conversation: conversation, ui: ui)
                    .id(conversation.id)
            } else {
                // Scrolls in a small window, or it would push the field out of it.
                GeometryReader { space in
                    ScrollView {
                        EmptyState(symbol: "bubble.left.and.bubble.right", title: "Ask about this meeting",
                                   message: "What was decided, who said what, what is left to do. Answers come only from this meeting, and show where each thing was said.")
                            .padding(.horizontal, 20)
                            .frame(minHeight: space.size.height)
                    }
                    .scrollBounceBehavior(.basedOnSize)
                }
            }
            // An answer being written keeps the field, which has its Stop button.
            if let missing, conversation?.isAnswering != true {
                notReady(missing)
            } else {
                field(conversation)
            }
        }
        .background(.background)
        // Not a Divider, which is horizontal outside a stack.
        .overlay(alignment: .leading) { Rectangle().fill(.separator).frame(width: 1) }
        .onChange(of: state.question) { ui.meetingQuestions[meeting.id] = state.question }
        .confirmationDialog("Delete this meeting's chat?", isPresented: $state.confirmingDelete) {
            Button("Delete", role: .destructive) {
                if let conversation { chats.delete(conversation.id) }
            }
        } message: {
            Text("It can't be recovered. The meeting is not touched.")
        }
    }

    private func header(_ conversation: Conversation?) -> some View {
        HStack(spacing: 12) {
            Text("Ask this meeting").font(.headline).lineLimit(1)
            Spacer()
            if conversation != nil {
                Button {
                    state.confirmingDelete = true
                } label: {
                    Image(systemName: "trash")
                }
                .help("Delete this chat")
            }
            Button(action: onClose) {
                Image(systemName: "xmark")
            }
            .help("Close the chat")
        }
        .buttonStyle(.borderless)
        .padding(.horizontal, 16)
        .padding(.vertical, 10)
    }

    private func field(_ conversation: Conversation?) -> some View {
        VStack(spacing: 6) {
            AskBar(text: $state.question,
                   prompt: conversation == nil ? "Ask about this meeting" : "Ask a follow-up",
                   onStop: conversation.flatMap { open in open.isAnswering ? { chats.stop(open.id) } : nil }) {
                guard chats.ask(state.question, inside: meeting) else { return false }
                state.question = ""
                return true
            }
            if let conversation {
                // Its place is kept until the first answer ends, as in Chats.
                UsageLine(usage: conversation.usage ?? ChatUsage(contextTokens: 0, contextLimit: 1, spentTokens: 0))
                    .opacity(conversation.usage == nil ? 0 : 1)
                    .accessibilityHidden(conversation.usage == nil)
                    .allowsHitTesting(conversation.usage != nil)
                    .padding(.horizontal, 6)
            }
        }
        .padding(12)
    }

    // MARK: - Not ready

    /// Why this meeting can't be asked about, in place of the question field.
    private var missing: String? {
        if store.recordingFolder == meeting.id { return "You can ask about this meeting once it is recorded and summarized." }
        if !meeting.hasTranscript {
            return meeting.hasAudio ? "Questions need the transcript and the summary."
                                    : "This meeting has no transcript to answer from."
        }
        if !meeting.hasSummary { return "Questions need the summary. Summarize this meeting first." }
        if search.outdated.contains(meeting.folder.lastPathComponent) {
            return "The transcript changed after the summary. Summarize again to ask about it."
        }
        return nil
    }

    private func notReady(_ reason: String) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            Text(reason)
                .foregroundStyle(.secondary)
                .fixedSize(horizontal: false, vertical: true)  // or it is cut to one line
            if let job = store.jobs[meeting.id] {
                JobProgress(label: job)
            } else if store.recordingFolder == meeting.id {
                EmptyView()
            } else if meeting.hasTranscript {
                Button {
                    store.summarize(meeting)
                } label: {
                    Label(meeting.hasSummary ? "Summarize Again" : "Summarize", systemImage: "sparkles")
                }
                .buttonStyle(.borderedProminent)
            } else if meeting.hasAudio {
                Button("Transcribe & Summarize") { store.transcribe(meeting, thenSummarize: true) }
                    .buttonStyle(.borderedProminent)
            }
        }
        .font(.callout)
        .padding(12)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(.quaternary.opacity(0.4), in: RoundedRectangle(cornerRadius: 8))
        .padding(12)
    }
}
