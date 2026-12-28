import SwiftUI

/// Home, Ask, and the meetings, with how the Mac is doing at the bottom.
struct Sidebar: View {
    @EnvironmentObject private var store: MeetingStore
    @EnvironmentObject private var preferences: Preferences
    @ObservedObject var ui: ViewState

    var body: some View {
        let groups = MeetingGroup.make(found)
        VStack(spacing: 0) {
            list(groups)
                // Made again with each choice: going between "Dark" and "Match the Mac" while the
                // Mac is dark leaves the search field with a text too faint to read.
                .id(preferences.appearance)
            // Under the list, not over it: the sidebar's glass would show both.
            HealthBar(expanded: $ui.healthExpanded)
        }
        .onAppear { store.refresh() }
    }

    private func list(_ groups: [MeetingGroup]) -> some View {
        List(selection: $ui.selection) {
            Section {
                Label("Home", systemImage: "house").tag(SidebarItem.home)
                Label("Ask", systemImage: "bubble.left").tag(SidebarItem.chats)
            }
            ForEach(groups) { group in
                Section(group.title) {
                    ForEach(group.meetings) { meeting in
                        SidebarRow(meeting: meeting).tag(SidebarItem.meeting(meeting.id))
                    }
                }
            }
        }
        .searchable(text: $ui.search, placement: .sidebar, prompt: "Search meetings")
        .overlay {
            if groups.isEmpty && !store.meetings.isEmpty {
                Text("No meeting title matches “\(ui.search)”.")
                    .foregroundStyle(.secondary)
                    .multilineTextAlignment(.center)
                    .padding()
            }
        }
    }

    private var found: [Meeting] {
        let query = ui.search.trimmingCharacters(in: .whitespaces)
        return query.isEmpty ? store.meetings : store.meetings.filter { $0.title.localizedCaseInsensitiveContains(query) }
    }
}

struct SidebarRow: View {
    @EnvironmentObject private var store: MeetingStore
    @EnvironmentObject private var session: MeetingSession
    let meeting: Meeting

    private var isRecording: Bool { store.recordingFolder == meeting.id }

    var body: some View {
        HStack(spacing: 8) {
            VStack(alignment: .leading, spacing: 1) {
                Text(isRecording ? session.displayTitle : meeting.title)
                    .fontWeight(.medium)
                    .lineLimit(1)
                Text(subtitle)
                    .font(.system(size: 11))
                    .foregroundStyle(.secondary)
                    .lineLimit(1)
            }
            Spacer(minLength: 0)
            status.frame(width: 16)
        }
        .padding(.vertical, 3)
        .contextMenu { MeetingMenu(meeting: meeting) }
    }

    /// Only what is happening or left to do: a finished meeting has no mark.
    @ViewBuilder
    private var status: some View {
        if isRecording {
            Circle().fill(Theme.recording).frame(width: 8, height: 8).help("Recording")
        } else if store.isQueued(meeting) {
            Image(systemName: "clock").foregroundStyle(.secondary).help("Waiting to transcribe")
        } else if let status = store.jobs[meeting.id] {
            ProgressRing(fraction: JobStep(status: status)?.progress(status), size: 14).help(status)
        } else if let failure = store.failures[meeting.id] {
            Image(systemName: "exclamationmark.triangle.fill").foregroundStyle(Theme.warning).help(failure)
        } else if !meeting.hasTranscript && meeting.hasAudio {
            Circle().strokeBorder(.secondary, lineWidth: 1.5).frame(width: 8, height: 8).help("Not transcribed yet")
        }
    }

    private var subtitle: String {
        if let status = store.jobs[meeting.id] { return status }
        if store.failures[meeting.id] != nil { return "Failed" }
        if isRecording { return "Recording" }
        guard let date = meeting.startedAt else { return "" }
        let calendar = Calendar.current
        let when = calendar.isDateInToday(date) || calendar.isDateInYesterday(date)
            ? date.formatted(date: .omitted, time: .shortened)
            : date.formatted(.dateTime.day().month(.abbreviated))
        return [when, meeting.duration.map(formatDuration)].compactMap { $0 }.joined(separator: " · ")
    }
}

/// How the Mac and the recording are doing, and Settings.
struct HealthBar: View {
    @EnvironmentObject private var health: SystemHealth
    @EnvironmentObject private var session: MeetingSession
    @EnvironmentObject private var preferences: Preferences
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
        VStack(alignment: .leading, spacing: 10) {
            if expanded {
                // At most this tall: more would push the window's content off the screen.
                ScrollView { details(issues) }
                    .scrollBounceBehavior(.basedOnSize)
                    .frame(maxHeight: 200)
                    .fixedSize(horizontal: false, vertical: true)
            }
            HStack(spacing: 8) {
                Button { expanded.toggle() } label: {
                    HStack(spacing: 8) {
                        icon(for: issues.first?.severity)
                        Text(issues.first?.title ?? "Mac is running fine").lineLimit(1)
                        if issues.count > 1 { Text("+\(issues.count - 1)") }
                        Spacer(minLength: 0)
                    }
                    .foregroundStyle(.secondary)
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .help(expanded ? "Hide details" : "Show details")
                Menu {
                    Picker("Appearance", selection: $preferences.appearance) {
                        ForEach(Appearance.allCases) { Label($0.label, systemImage: $0.symbol).tag($0) }
                    }
                    .pickerStyle(.inline)
                } label: {
                    Label("Appearance", systemImage: preferences.appearance.symbol)
                }
                .menuStyle(.button)
                .buttonStyle(IconButtonStyle(size: 28))
                .menuIndicator(.hidden)
                .fixedSize()
                .help("Appearance: \(preferences.appearance.label)")
                SettingsLink {
                    Label("Settings", systemImage: "gearshape")
                }
                .buttonStyle(IconButtonStyle(size: 28))
                .help("Settings (⌘,)")
            }
        }
        .font(.detail)
        .padding(.leading, 18)
        .padding(.trailing, 10)
        .padding(.vertical, 8)
        .background(background(for: issues.first?.severity))
        .motion(Motion.swap, value: expanded)
    }

    private func details(_ issues: [HealthIssue]) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            ForEach(issues) { issue in
                HStack(alignment: .firstTextBaseline, spacing: 8) {
                    icon(for: issue.severity)
                    VStack(alignment: .leading, spacing: 2) {
                        Text(issue.title).fontWeight(.medium)
                        Text(issue.advice).foregroundStyle(.secondary)
                    }
                }
            }
            Text(health.summary).foregroundStyle(.secondary)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    private func icon(for severity: HealthIssue.Severity?) -> some View {
        switch severity {
        case .critical: Image(systemName: "exclamationmark.octagon.fill").foregroundStyle(Theme.recording)
        case .warning: Image(systemName: "exclamationmark.triangle.fill").foregroundStyle(Theme.warning)
        case .info: Image(systemName: "info.circle").foregroundStyle(Theme.accent)
        case nil: Image(systemName: "checkmark").foregroundStyle(Theme.success)
        }
    }

    private func background(for severity: HealthIssue.Severity?) -> Color {
        switch severity {
        case .critical: Theme.recording.opacity(0.12)
        case .warning: Theme.warning.opacity(0.12)
        default: .clear
        }
    }
}
