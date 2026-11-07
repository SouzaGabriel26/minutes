import SwiftUI

@main
struct MinutesApp: App {
    @StateObject private var store: MeetingStore
    @StateObject private var session: MeetingSession
    @StateObject private var health = SystemHealth()
    @StateObject private var preferences = Preferences.shared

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
                .environmentObject(preferences)
                .frame(minWidth: 720, minHeight: 480)
                .tint(Theme.accent)
                .onAppear { health.start() }
        }
        .defaultSize(width: 980, height: 660)

        Settings {
            SettingsView().environmentObject(preferences)
        }
    }
}

enum SidebarItem: Hashable {
    case recorder
    case meeting(String)
}

/// Plain @State needs the SwiftUIMacros plugin, which only ships with Xcode.
final class ViewState: ObservableObject {
    @Published var selection: SidebarItem? = .recorder
    @Published var draft = ""
    @Published var healthExpanded = false
}

struct ContentView: View {
    @EnvironmentObject private var store: MeetingStore
    @EnvironmentObject private var session: MeetingSession
    @EnvironmentObject private var preferences: Preferences
    @StateObject private var ui = ViewState()

    var body: some View {
        NavigationSplitView {
            sidebar
                .navigationSplitViewColumnWidth(min: 220, ideal: 260)
        } detail: {
            switch ui.selection {
            case .meeting(let id):
                if let meeting = store.meetings.first(where: { $0.id == id }) {
                    MeetingDetailView(meeting: meeting) { ui.selection = .recorder }
                        .id(meeting.id)
                } else {
                    placeholder
                }
            case .recorder:
                RecorderView(ui: ui)
            case nil:
                placeholder
            }
        }
        .toolbar {
            ToolbarItem {
                Button {
                    preferences.pinned.toggle()
                } label: {
                    Label("Keep on Top", systemImage: preferences.pinned ? "pin.fill" : "pin")
                }
                .help(preferences.pinned ? "Keep on top: on" : "Keep on top: off")
            }
        }
        .onAppear { applyPinned() }
        .onChange(of: preferences.pinned) { applyPinned() }
        .onChange(of: session.isRecording) {
            if session.isRecording { ui.selection = .recorder }
        }
    }

    private var sidebar: some View {
        List(selection: $ui.selection) {
            Section {
                Label {
                    Text(session.isRecording ? "Recording…" : "New Meeting")
                } icon: {
                    Image(systemName: session.isRecording ? "record.circle.fill" : "plus.circle")
                        .foregroundStyle(session.isRecording ? .red : .accentColor)
                }
                .tag(SidebarItem.recorder)
            }
            Section("Meetings") {
                ForEach(store.meetings) { meeting in
                    SidebarRow(meeting: meeting)
                        .tag(SidebarItem.meeting(meeting.id))
                }
            }
        }
        .safeAreaInset(edge: .bottom, spacing: 0) {
            VStack(spacing: 0) {
                Divider()
                HealthBar(expanded: $ui.healthExpanded)
            }
            .background(.bar)
        }
        .onAppear { store.refresh() }
    }

    private var placeholder: some View {
        Text("Select a meeting").foregroundStyle(.secondary)
            .frame(maxWidth: .infinity, maxHeight: .infinity)
    }

    private func applyPinned() {
        DispatchQueue.main.async {
            NSApp.windows.forEach { $0.level = preferences.pinned ? .floating : .normal }
        }
    }
}

struct SidebarRow: View {
    @EnvironmentObject private var store: MeetingStore
    let meeting: Meeting

    var body: some View {
        VStack(alignment: .leading, spacing: 2) {
            Text(meeting.title).lineLimit(1)
            HStack(spacing: 4) {
                if let step = store.jobs[meeting.id] {
                    ProgressView().controlSize(.mini)
                    Text(step)
                } else if store.failures[meeting.id] != nil {
                    Image(systemName: "exclamationmark.triangle.fill").foregroundStyle(.orange)
                    Text("Failed")
                } else if store.recordingFolder == meeting.id {
                    Image(systemName: "record.circle").foregroundStyle(.red)
                    Text("Recording")
                } else if let date = meeting.startedAt {
                    if !meeting.hasTranscript && meeting.hasAudio {
                        Text(date.formatted(date: .abbreviated, time: .omitted) + " · Not transcribed")
                    } else {
                        Text(date.formatted(date: .abbreviated, time: .shortened))
                    }
                    if meeting.hasSummary {
                        Image(systemName: "sparkles")
                    }
                }
            }
            .font(.caption)
            .foregroundStyle(.secondary)
            .lineLimit(1)
        }
        .padding(.vertical, 2)
        .contextMenu {
            Button("Open Folder") { store.openFolder(meeting) }
            Button("Open in VS Code") { store.openInVSCode(meeting) }
        }
    }
}

struct SettingsView: View {
    @EnvironmentObject private var preferences: Preferences

    var body: some View {
        Form {
            Toggle("Keep audio after transcribing", isOn: $preferences.keepAudio)
            Text("Off by default: audio is deleted once the transcript exists (~230 MB per hour). Keep it if you want to transcribe again later.")
                .font(.caption)
                .foregroundStyle(.secondary)
            Toggle("Keep window on top of other apps", isOn: $preferences.pinned)
        }
        .padding(20)
        .frame(width: 420)
    }
}
