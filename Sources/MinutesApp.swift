import SwiftUI

@main
struct MinutesApp: App {
    @StateObject private var store: MeetingStore
    @StateObject private var session: MeetingSession
    @StateObject private var health = SystemHealth()

    init() {
        let store = MeetingStore()
        _store = StateObject(wrappedValue: store)
        _session = StateObject(wrappedValue: MeetingSession(store: store))
    }

    var body: some Scene {
        Window("Minutes", id: "main") {
            ContentView()
                .environmentObject(store)
                .environmentObject(session)
                .environmentObject(health)
                .frame(minWidth: 360, minHeight: 460)
                .onAppear { health.start() }
        }
        .defaultSize(width: 400, height: 600)
    }
}

/// Plain @State needs the SwiftUIMacros plugin, which only ships with Xcode.
final class ViewState: ObservableObject {
    @Published var draft = ""
    @Published var pinned = true
    @Published var healthExpanded = false
}

struct ContentView: View {
    @EnvironmentObject private var session: MeetingSession
    @StateObject private var ui = ViewState()
    @FocusState private var noteFieldFocused: Bool

    var body: some View {
        VStack(spacing: 0) {
            HealthBar(expanded: $ui.healthExpanded)
            Divider()
            header
            Divider()
            if session.isRecording {
                notesList
                Divider()
                noteInput
            } else {
                MeetingsList()
            }
        }
        .onAppear { setPinned(ui.pinned) }
    }

    private var header: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack {
                TextField("Meeting title", text: $session.title)
                    .textFieldStyle(.roundedBorder)
                    .disabled(session.isRecording)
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
                .disabled(session.isRecording)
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
            if session.isRecording {
                LevelMeters()
            }
            if case .failed(let message) = session.state {
                HStack(alignment: .top) {
                    Image(systemName: "exclamationmark.triangle.fill").foregroundStyle(.orange)
                    Text(message).font(.caption)
                    Spacer()
                    Button("OK") { session.dismissError() }.controlSize(.small)
                }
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
                    Text("Type a note below and press Enter.")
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
            .onSubmit {
                session.addNote(ui.draft)
                ui.draft = ""
                noteFieldFocused = true
            }
            .padding(12)
    }

    private func setPinned(_ on: Bool) {
        DispatchQueue.main.async {
            NSApp.windows.forEach { $0.level = on ? .floating : .normal }
        }
    }
}

// MARK: - Health

struct HealthBar: View {
    @EnvironmentObject private var health: SystemHealth
    @EnvironmentObject private var session: MeetingSession
    @Binding var expanded: Bool

    var body: some View {
        TimelineView(.periodic(from: .now, by: 2)) { context in
            let issues = (session.captureIssues(now: context.date) + health.issues)
                .sorted { $0.severity > $1.severity }
            VStack(alignment: .leading, spacing: 6) {
                Button {
                    expanded.toggle()
                } label: {
                    HStack(spacing: 6) {
                        icon(for: issues.first?.severity)
                        Text(issues.first?.title ?? "System OK")
                            .lineLimit(1)
                        if issues.count > 1 {
                            Text("+\(issues.count - 1)").foregroundStyle(.secondary)
                        }
                        Spacer()
                        Image(systemName: expanded ? "chevron.up" : "chevron.down")
                            .foregroundStyle(.secondary)
                    }
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)

                if expanded {
                    ForEach(issues) { issue in
                        HStack(alignment: .top, spacing: 6) {
                            icon(for: issue.severity)
                            VStack(alignment: .leading, spacing: 2) {
                                Text(issue.title)
                                Text(issue.advice).foregroundStyle(.secondary)
                            }
                        }
                    }
                    Text(health.summary).foregroundStyle(.secondary)
                }
            }
            .font(.caption)
            .padding(.horizontal, 12)
            .padding(.vertical, 8)
            .background(background(for: issues.first?.severity))
        }
    }

    private func icon(for severity: HealthIssue.Severity?) -> some View {
        switch severity {
        case .critical: Image(systemName: "exclamationmark.octagon.fill").foregroundStyle(.red)
        case .warning: Image(systemName: "exclamationmark.triangle.fill").foregroundStyle(.orange)
        case .info: Image(systemName: "info.circle.fill").foregroundStyle(.blue)
        case nil: Image(systemName: "checkmark.circle.fill").foregroundStyle(.green)
        }
    }

    private func background(for severity: HealthIssue.Severity?) -> Color {
        switch severity {
        case .critical: .red.opacity(0.12)
        case .warning: .orange.opacity(0.12)
        default: .clear
        }
    }
}

struct LevelMeters: View {
    @EnvironmentObject private var session: MeetingSession

    var body: some View {
        TimelineView(.periodic(from: .now, by: 0.25)) { _ in
            HStack(spacing: 12) {
                meter("Me", session.mic.stats.snapshot.level)
                meter("Them", session.system.stats.snapshot.level)
            }
            .font(.caption)
        }
    }

    private func meter(_ label: String, _ rms: Float) -> some View {
        // -60 dB … 0 dB mapped to 0 … 1
        let db = 20 * log10(max(rms, 1e-6))
        let fraction = CGFloat(min(max((db + 60) / 60, 0), 1))
        return HStack(spacing: 6) {
            Text(label).foregroundStyle(.secondary).frame(width: 34, alignment: .leading)
            GeometryReader { geometry in
                ZStack(alignment: .leading) {
                    Capsule().fill(.quaternary)
                    Capsule().fill(.green).frame(width: geometry.size.width * fraction)
                }
            }
            .frame(height: 6)
        }
    }
}

// MARK: - Meetings

struct MeetingsList: View {
    @EnvironmentObject private var store: MeetingStore

    var body: some View {
        List {
            ForEach(store.meetings) { meeting in
                MeetingRow(meeting: meeting)
            }
        }
        .overlay {
            if store.meetings.isEmpty {
                Text("Press Start when the meeting begins.").foregroundStyle(.secondary)
            }
        }
        .onAppear { store.refresh() }
    }
}

struct MeetingRow: View {
    @EnvironmentObject private var store: MeetingStore
    let meeting: Meeting

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack(alignment: .firstTextBaseline) {
                Text(meeting.title).fontWeight(.medium).lineLimit(1)
                Spacer()
                if let date = meeting.startedAt {
                    Text(date.formatted(date: .abbreviated, time: .shortened))
                        .font(.caption).foregroundStyle(.secondary)
                }
            }
            if let failure = store.failures[meeting.id] {
                Text(failure).font(.caption).foregroundStyle(.orange).lineLimit(3)
            }
            HStack(spacing: 6) {
                if let step = store.jobs[meeting.id] {
                    ProgressView().controlSize(.small)
                    Text(step).font(.caption).foregroundStyle(.secondary)
                } else {
                    if meeting.hasTranscript {
                        Button("Transcript") { store.open("transcript.md", in: meeting) }
                    } else {
                        Button("Transcribe") { store.transcribe(meeting) }
                    }
                    if meeting.hasSummary {
                        Button("Summary") { store.open("summary.md", in: meeting) }
                    } else if meeting.hasTranscript {
                        Button("Summarize") { store.summarize(meeting) }
                            .buttonStyle(.borderedProminent)
                    }
                }
                Spacer()
            }
            .controlSize(.small)
        }
        .padding(.vertical, 4)
        .contextMenu {
            Button("Open Folder") { store.openFolder(meeting) }
            Button("Open in VS Code") { store.openInVSCode(meeting) }
            Divider()
            Button("Transcribe Again") { store.transcribe(meeting) }
                .disabled(store.jobs[meeting.id] != nil)
            Button("Summarize Again") { store.summarize(meeting) }
                .disabled(store.jobs[meeting.id] != nil || !meeting.hasTranscript)
        }
    }
}
