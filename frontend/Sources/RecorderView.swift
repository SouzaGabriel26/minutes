import SwiftUI

/// The recorder: a big Start button when idle; while recording, the timer,
/// live meters, and the notes taken so far with a field to add more.
struct RecorderView: View {
    @EnvironmentObject private var session: MeetingSession
    @EnvironmentObject private var chats: ChatStore
    @EnvironmentObject private var health: SystemHealth
    @EnvironmentObject private var preferences: Preferences
    @ObservedObject var ui: ViewState
    @FocusState private var noteFieldFocused: Bool

    var body: some View {
        VStack(spacing: 0) {
            if case .failed(let message) = session.state {
                failure(message)
            }
            if session.isRecording {
                recordingHeader
                Divider()
                notesList
                noteInput
            } else {
                idle
            }
        }
        // The title shows in the Dock menu and Mission Control.
        .navigationTitle(preferences.discreet ? "Minutes" : session.isRecording ? "Recording" : "New Meeting")
        .animation(.easeInOut(duration: 0.25), value: session.isRecording)
    }

    // MARK: - Idle

    /// Centered, and scrolls when a notice doesn't fit in a small window.
    private var idle: some View {
        GeometryReader { space in
            ScrollView {
                idleContent.frame(minHeight: space.size.height)
            }
            .scrollBounceBehavior(.basedOnSize)
        }
    }

    private var idleContent: some View {
        VStack(spacing: 22) {
            Spacer()
            TextField("Untitled Meeting", text: $session.title)
                .textFieldStyle(.plain)
                .font(.system(size: 26, weight: .semibold))
                .multilineTextAlignment(.center)
                .frame(maxWidth: 420)
            Picker("Language", selection: $session.language) {
                ForEach(TranscriptLanguage.allCases) { Text($0.label).tag($0) }
            }
            .pickerStyle(.segmented)
            .labelsHidden()
            .fixedSize()
            .help("The language spoken in the meeting. Auto detects it from the audio.")
            recordButton
                .padding(.top, 8)
            VStack(spacing: 4) {
                Text("Start recording")
                    .font(.headline)
                Text("⌘↩")
                    .font(.callout.monospaced())
                    .foregroundStyle(.secondary)
            }
            AskBar(text: $ui.question, prompt: "Ask anything about your meetings",
                   startsFocused: !ui.question.isEmpty) {
                guard let id = chats.ask(ui.question) else { return false }
                ui.question = ""
                ui.conversation = id
                ui.selection = .chats
                return true
            }
            .frame(maxWidth: 480)
            SearchStatus(ui: ui)
                .frame(maxWidth: 480)
            Spacer()
            Text("Your microphone is recorded as “You” and your computer's audio as “Them”, with the voices on the other side told apart in the transcript when possible. Notes you take while you talk guide the summary.")
                .fixedSize(horizontal: false, vertical: true)
                .font(.callout)
                .foregroundStyle(.secondary)
                .multilineTextAlignment(.center)
                .frame(maxWidth: 440)
                .padding(.bottom, 24)
        }
        .padding(.horizontal, 24)
        .frame(maxWidth: .infinity)
        // macOS focuses the first text field, and a centered field shows its
        // cursor in the middle of the placeholder. Start unfocused; a click edits. A question
        // brought from a meeting's chat has the focus instead, so Enter asks it.
        .onAppear {
            guard ui.question.isEmpty else { return }
            DispatchQueue.main.async { NSApp.keyWindow?.makeFirstResponder(nil) }
        }
    }

    // MARK: - Recording

    private var recordingHeader: some View {
        HStack(alignment: .center, spacing: 20) {
            VStack(alignment: .leading, spacing: 6) {
                HStack(spacing: 6) {
                    Image(systemName: "circle.fill")
                        .font(.system(size: 9))
                        .foregroundStyle(Theme.recording)
                        .symbolEffect(.pulse, options: .repeating, isActive: !health.isThermallyThrottled)
                    Text(session.displayTitle)
                        .font(.headline)
                        .lineLimit(1)
                    Text(session.language.label)
                        .font(.caption)
                        .foregroundStyle(.secondary)
                        .padding(.horizontal, 6)
                        .padding(.vertical, 1)
                        .background(.quaternary, in: Capsule())
                }
                if case .recording(let since) = session.state {
                    TimelineView(.periodic(from: since, by: 1)) { context in
                        Text(formatElapsed(context.date.timeIntervalSince(since)))
                            .font(.system(size: 40, weight: .light).monospacedDigit())
                            .contentTransition(.numericText())
                    }
                }
                LevelMeters()
                    .frame(maxWidth: 360)
                if let label = health.pressureLabel {
                    pressureChip(label: label, level: health.machinePressure)
                }
            }
            Spacer()
            VStack(spacing: 6) {
                recordButton
                Text("Stop  ⌘.")
                    .font(.caption)
                    .foregroundStyle(.secondary)
            }
        }
        .padding(.horizontal, 24)
        .padding(.vertical, 18)
    }

    private func pressureChip(label: String, level: SystemHealth.MachinePressure) -> some View {
        Button {
            ui.healthExpanded = true
        } label: {
            HStack(spacing: 5) {
                Image(systemName: pressureIcon(for: level))
                Text(label)
            }
            .font(.caption.weight(.medium))
            .foregroundStyle(pressureColor(for: level))
            .padding(.horizontal, 8)
            .padding(.vertical, 3)
            .background(pressureBackground(for: level), in: Capsule())
        }
        .buttonStyle(.plain)
        .help("Machine is under stress. Click to expand System Health in the sidebar.")
    }

    private func pressureIcon(for level: SystemHealth.MachinePressure) -> String {
        switch level {
        case .critical: "exclamationmark.octagon.fill"
        case .high: "exclamationmark.triangle.fill"
        case .elevated: "thermometer.medium"
        case .normal: "checkmark.circle.fill"
        }
    }

    private func pressureColor(for level: SystemHealth.MachinePressure) -> Color {
        switch level {
        case .critical: .red
        case .high: .orange
        case .elevated: .secondary
        case .normal: .green
        }
    }

    private func pressureBackground(for level: SystemHealth.MachinePressure) -> Color {
        switch level {
        case .critical: .red.opacity(0.14)
        case .high: .orange.opacity(0.14)
        case .elevated: .secondary.opacity(0.14)
        case .normal: .green.opacity(0.14)
        }
    }

    private var recordButton: some View {
        Button {
            if session.isRecording {
                if let folder = session.stop() {
                    ui.selection = .meeting(folder.path)
                }
            } else {
                Task {
                    await session.start()
                    noteFieldFocused = true
                }
            }
        } label: {
            Text(session.isRecording ? "Stop" : "Start")
        }
        .buttonStyle(RecordButtonStyle(isRecording: session.isRecording))
        .keyboardShortcut(session.isRecording ? KeyEquivalent(".") : .return, modifiers: .command)
        .help(session.isRecording ? "Stop recording (⌘.)" : "Start recording (⌘↩)")
    }

    private var notesList: some View {
        ScrollViewReader { proxy in
            List {
                ForEach(session.notes) { note in
                    HStack(alignment: .firstTextBaseline, spacing: 10) {
                        Text(formatElapsed(note.elapsed))
                            .font(.caption.monospacedDigit())
                            .foregroundStyle(Theme.accent)
                            .padding(.horizontal, 6)
                            .padding(.vertical, 2)
                            .background(Theme.accent.opacity(0.12), in: RoundedRectangle(cornerRadius: 5))
                        Text(note.text)
                            .textSelection(.enabled)
                    }
                    .padding(.vertical, 3)
                    .id(note.id)
                    .contextMenu {
                        Button("Delete Note", role: .destructive) { session.deleteNote(note) }
                    }
                }
            }
            .scrollContentBackground(.hidden)
            .overlay {
                if session.notes.isEmpty {
                    VStack(spacing: 6) {
                        Image(systemName: "note.text")
                            .font(.title)
                            .foregroundStyle(.tertiary)
                        Text("No notes yet")
                            .font(.headline)
                        Text("Write what matters as it happens. Each note is stamped with the time and steers the summary.")
                            .font(.callout)
                            .foregroundStyle(.secondary)
                            .multilineTextAlignment(.center)
                            .frame(maxWidth: 320)
                    }
                }
            }
            .onChange(of: session.notes.count) {
                if let last = session.notes.last {
                    withAnimation { proxy.scrollTo(last.id, anchor: .bottom) }
                }
            }
        }
    }

    private var noteInput: some View {
        HStack(alignment: .bottom, spacing: 8) {
            TextField("Add a note…", text: $ui.draft, axis: .vertical)
                .lineLimit(1...4)
                .textFieldStyle(.plain)
                .focused($noteFieldFocused)
                .onSubmit(addNote)
            Button(action: addNote) {
                Image(systemName: "arrow.up.circle.fill")
                    .font(.title2)
            }
            .buttonStyle(.plain)
            .foregroundStyle(ui.draft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
                             ? AnyShapeStyle(.tertiary) : AnyShapeStyle(Theme.accent))
            .help("Add note (Enter)")
        }
        .padding(.horizontal, 12)
        .padding(.vertical, 8)
        .background(.background, in: RoundedRectangle(cornerRadius: 10))
        .overlay(RoundedRectangle(cornerRadius: 10).strokeBorder(.quaternary))
        .padding(12)
    }

    private func addNote() {
        session.addNote(ui.draft)
        ui.draft = ""
        noteFieldFocused = true
    }

    private func failure(_ message: String) -> some View {
        HStack(alignment: .top, spacing: 8) {
            Image(systemName: "exclamationmark.triangle.fill").foregroundStyle(.orange)
            Text(message).font(.callout).textSelection(.enabled)
            Spacer()
            Button("Dismiss") { session.dismissError() }.controlSize(.small)
        }
        .padding(12)
        .background(.orange.opacity(0.12))
    }
}

/// Live input levels of both channels, so a silent mic or missing system
/// audio is obvious at a glance.
struct LevelMeters: View {
    @EnvironmentObject private var session: MeetingSession
    @EnvironmentObject private var health: SystemHealth

    var body: some View {
        // Under serious/critical thermal throttling, slow the redraw cadence
        // and drop per-tick animations to reduce WindowServer/UI overhead.
        let throttled = health.isThermallyThrottled
        TimelineView(.periodic(from: .now, by: throttled ? 0.5 : 0.15)) { _ in
            VStack(spacing: 5) {
                meter("You", session.mic.stats.snapshot.level, throttled: throttled)
                meter("Them", session.system.stats.snapshot.level, throttled: throttled)
            }
            .font(.caption)
        }
    }

    private func meter(_ label: String, _ rms: Float, throttled: Bool) -> some View {
        // -60 dB … 0 dB mapped to 0 … 1
        let db = 20 * log10(max(rms, 1e-6))
        let fraction = CGFloat(min(max((db + 60) / 60, 0), 1))
        return HStack(spacing: 8) {
            Text(label).foregroundStyle(.secondary).frame(width: 34, alignment: .leading)
            GeometryReader { geometry in
                ZStack(alignment: .leading) {
                    Capsule().fill(.quaternary)
                    Capsule()
                        .fill(Theme.color(forSpeaker: label).gradient)
                        .frame(width: max(4, geometry.size.width * fraction))
                        .animation(throttled ? nil : .linear(duration: 0.15), value: fraction)
                }
            }
            .frame(height: 5)
        }
    }
}

struct HealthBar: View {
    @EnvironmentObject private var health: SystemHealth
    @EnvironmentObject private var session: MeetingSession
    @Binding var expanded: Bool

    var body: some View {
        if session.isRecording {
            TimelineView(.periodic(from: .now, by: 2)) { context in
                content(issues: (session.captureIssues(now: context.date) + health.issues)
                    .sorted { $0.severity > $1.severity })
            }
        } else {
            content(issues: health.issues)
        }
    }

    private func content(issues: [HealthIssue]) -> some View {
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
                    Image(systemName: expanded ? "chevron.down" : "chevron.up")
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
