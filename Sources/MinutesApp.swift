import SwiftUI

@main
struct MinutesApp: App {
    @StateObject private var session = MeetingSession()

    var body: some Scene {
        Window("Minutes", id: "main") {
            ContentView()
                .environmentObject(session)
                .frame(minWidth: 340, minHeight: 420)
        }
        .defaultSize(width: 380, height: 540)
    }
}

struct ContentView: View {
    @EnvironmentObject private var session: MeetingSession
    // Plain @State needs the SwiftUIMacros plugin, which only ships with Xcode.
    @StateObject private var ui = ViewState()
    @FocusState private var noteFieldFocused: Bool

    var body: some View {
        VStack(spacing: 0) {
            header
            Divider()
            notesList
            Divider()
            noteInput
            footer
        }
        .onAppear { setPinned(ui.pinned) }
    }

    private var header: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack {
                TextField("Meeting title", text: $session.title)
                    .textFieldStyle(.roundedBorder)
                    .disabled(session.isRecording || session.isBusy)
                Button {
                    ui.pinned.toggle()
                    setPinned(ui.pinned)
                } label: {
                    Image(systemName: ui.pinned ? "pin.fill" : "pin")
                }
                .buttonStyle(.borderless)
                .help(ui.pinned ? "Keep on top: on" : "Keep on top: off")
            }
            HStack {
                Picker("Language", selection: $session.language) {
                    ForEach(TranscriptLanguage.allCases) { Text($0.label).tag($0) }
                }
                .labelsHidden()
                .fixedSize()
                .disabled(session.isRecording || session.isBusy)
                Spacer()
                if case .recording(let since) = session.state {
                    TimelineView(.periodic(from: since, by: 1)) { context in
                        Label(formatElapsed(context.date.timeIntervalSince(since)), systemImage: "record.circle")
                            .foregroundStyle(.red)
                            .monospacedDigit()
                    }
                }
                recordButton
            }
        }
        .padding(12)
    }

    @ViewBuilder
    private var recordButton: some View {
        if session.isRecording {
            Button("Stop") { session.stop() }
                .keyboardShortcut(".", modifiers: .command)
                .tint(.red)
                .buttonStyle(.borderedProminent)
        } else {
            Button("Start") {
                Task {
                    await session.start()
                    noteFieldFocused = true
                }
            }
            .disabled(session.isBusy)
            .buttonStyle(.borderedProminent)
        }
    }

    private var notesList: some View {
        ScrollViewReader { proxy in
            List {
                ForEach(session.notes) { note in
                    HStack(alignment: .firstTextBaseline, spacing: 8) {
                        Text(formatElapsed(note.elapsed))
                            .font(.caption.monospacedDigit())
                            .foregroundStyle(.secondary)
                        Text(note.text)
                            .textSelection(.enabled)
                    }
                    .id(note.id)
                    .contextMenu {
                        Button("Delete", role: .destructive) { session.deleteNote(note) }
                    }
                }
            }
            .overlay {
                if session.notes.isEmpty {
                    Text(session.isRecording ? "Type a note below and press Enter." : "Press Start when the meeting begins.")
                        .foregroundStyle(.secondary)
                }
            }
            .onChange(of: session.notes.count) {
                if let last = session.notes.last { proxy.scrollTo(last.id, anchor: .bottom) }
            }
        }
    }

    private var noteInput: some View {
        TextField("Note (Enter to add)", text: $ui.draft, axis: .vertical)
            .lineLimit(1...4)
            .textFieldStyle(.plain)
            .focused($noteFieldFocused)
            .disabled(!session.isRecording)
            .onSubmit {
                session.addNote(ui.draft)
                ui.draft = ""
                noteFieldFocused = true
            }
            .padding(12)
    }

    @ViewBuilder
    private var footer: some View {
        switch session.state {
        case .idle, .recording:
            EmptyView()
        case .processing(let step):
            footerBar {
                ProgressView().controlSize(.small)
                Text(step).foregroundStyle(.secondary)
                Spacer()
            }
        case .done:
            footerBar {
                Image(systemName: "checkmark.circle.fill").foregroundStyle(.green)
                Text("Ready")
                Spacer()
                Button("Folder") { session.openFolder() }
                Button("Summary") { session.openSummary() }
                Button("New") { session.reset() }
            }
        case .failed(let message):
            footerBar {
                Image(systemName: "exclamationmark.triangle.fill").foregroundStyle(.orange)
                Text(message).font(.caption).lineLimit(3)
                Spacer()
                if session.folder != nil {
                    Button("Retry") { session.reprocess() }
                }
                Button("New") { session.reset() }
            }
        }
    }

    private func footerBar<Content: View>(@ViewBuilder _ content: () -> Content) -> some View {
        VStack(spacing: 0) {
            Divider()
            HStack(spacing: 8, content: content).padding(10)
        }
        .background(.bar)
    }

    private func setPinned(_ on: Bool) {
        DispatchQueue.main.async {
            NSApp.windows.forEach { $0.level = on ? .floating : .normal }
        }
    }
}

final class ViewState: ObservableObject {
    @Published var draft = ""
    @Published var pinned = true
}
