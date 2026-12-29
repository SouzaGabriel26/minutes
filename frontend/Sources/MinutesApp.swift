import SwiftUI

@main
struct MinutesApp: App {
    @StateObject private var store: MeetingStore
    @StateObject private var session: MeetingSession
    @StateObject private var chats: ChatStore
    @StateObject private var health = SystemHealth()
    @StateObject private var preferences = Preferences.shared
    @NSApplicationDelegateAdaptor(AppDelegate.self) private var appDelegate

    init() {
        let store = MeetingStore()
        let session = MeetingSession(store: store)
        let chats = ChatStore()
        store.onDeleted = { [weak chats] in chats?.deleteChatsOfDeletedMeetings() }
        _store = StateObject(wrappedValue: store)
        _session = StateObject(wrappedValue: session)
        _chats = StateObject(wrappedValue: chats)
        AppDelegate.session = session
        AppDelegate.store = store
        AppDelegate.chats = chats
    }

    var body: some Scene {
        Window("Minutes", id: "main") {
            ContentView()
                .environmentObject(store)
                .environmentObject(store.search)
                .environmentObject(session)
                .environmentObject(chats)
                .environmentObject(health)
                .environmentObject(preferences)
                .frame(minWidth: 720, minHeight: 480)
                .tint(Theme.accent)
                .onAppear { health.start() }
        }
        .defaultSize(width: 980, height: 660)

        Settings {
            SettingsView()
                .environmentObject(preferences)
                .environmentObject(store)
        }

        MenuBarExtra(isInserted: Binding(get: { !preferences.discreet }, set: { _ in })) {
            MenuBarContent().environmentObject(session)
        } label: {
            MenuBarIcon(session: session)
        }
    }
}

enum SidebarItem: Hashable {
    case recorder
    case chats
    case meeting(String)
}

/// Plain @State needs the SwiftUIMacros plugin, which only ships with Xcode.
final class ViewState: ObservableObject {
    @Published var selection: SidebarItem? = .recorder
    @Published var draft = ""
    @Published var search = ""
    @Published var healthExpanded = false
    /// The question typed on the home screen.
    @Published var question = ""
    /// The conversation open in Chats; nil shows the list. Kept while a citation is
    /// being read, so Chats goes back to it.
    @Published var conversation: UUID? {
        didSet { if conversation != oldValue { followUp = "" } }  // it was meant for the other one
    }
    /// The question typed in Chats, kept like the conversation is.
    @Published var followUp = ""
    /// The moment a citation opened its meeting at, until another item is selected.
    @Published var moment: Moment?
    /// The chat next to a meeting. It stays open from one meeting to the next.
    @Published var isMeetingChatOpen = false
    /// The question typed in each meeting's chat. Not published: only its field shows it, and
    /// drawing the meeting again at each letter would read its transcript again.
    var meetingQuestions: [String: String] = [:]

    struct Moment: Equatable {
        let id = UUID()  // the same citation can be clicked twice
        let meeting: String
        /// nil when what is cited has no single moment, such as the summary's TL;DR.
        let ms: Int?
    }

    func open(_ meeting: Meeting, at ms: Int?) {
        moment = Moment(meeting: meeting.id, ms: ms)
        selection = .meeting(meeting.id)
    }

    /// Takes a question to the home chat, without asking it: there it may need other words.
    func takeToHomeChat(_ question: String, isRecording: Bool) {
        if isRecording {  // the home screen is the recording, with no question field
            conversation = nil
            followUp = question
            selection = .chats
        } else {
            self.question = question
            selection = .recorder
        }
    }
}

struct ContentView: View {
    @EnvironmentObject private var store: MeetingStore
    @EnvironmentObject private var session: MeetingSession
    @EnvironmentObject private var health: SystemHealth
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
                    // Checked here too: the moment is cleared only after the selection's update.
                    MeetingDetailView(meeting: meeting, moment: ui.moment.flatMap { $0.meeting == id ? $0 : nil },
                                      ui: ui, isChatOpen: $ui.isMeetingChatOpen) { ui.selection = .recorder }
                        .id(meeting.id)
                } else {
                    placeholder
                }
            case .recorder:
                RecorderView(ui: ui)
            case .chats:
                ChatsView(ui: ui)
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
                .disabled(preferences.discreet)
            }
            // Without a visible button, Settings is reachable only through ⌘,
            // or the app menu, which is easy to miss.
            ToolbarItem {
                SettingsLink {
                    Label("Settings", systemImage: "gearshape")
                }
                .help("Settings (⌘,)")
            }
        }
        .onAppear { applyPinned() }
        .onChange(of: preferences.pinned) { applyPinned() }
        .onChange(of: preferences.discreet) { applyPinned() }
        .onChange(of: session.isRecording) {
            if session.isRecording { ui.selection = .recorder }
        }
        .onChange(of: ui.selection) {
            if let moment = ui.moment, ui.selection != .meeting(moment.meeting) { ui.moment = nil }
        }
        // Stop can come from the menu bar or the Dock too: open the meeting it saved.
        .onChange(of: store.recordingFolder) { stopped, now in
            if now == nil, let stopped, ui.selection == .recorder { ui.selection = .meeting(stopped) }
        }
    }

    private var sidebar: some View {
        List(selection: $ui.selection) {
            Section {
                Label {
                    Text(session.isRecording ? "Recording…" : "New Meeting")
                } icon: {
                    if session.isRecording {
                        Image(systemName: "record.circle.fill")
                            .foregroundStyle(Theme.recording)
                            .symbolEffect(.pulse, options: .repeating, isActive: !health.isThermallyThrottled)
                    } else {
                        Image(systemName: "plus.circle.fill")
                            .foregroundStyle(Theme.accent)
                    }
                }
                .tag(SidebarItem.recorder)
                Label {
                    Text("Chats")
                } icon: {
                    Image(systemName: "bubble.left.and.bubble.right.fill").foregroundStyle(Theme.accent)
                }
                .tag(SidebarItem.chats)
            }
            ForEach(groupedMeetings, id: \.title) { group in
                Section(group.title) {
                    ForEach(group.meetings) { meeting in
                        SidebarRow(meeting: meeting, isThermallyThrottled: health.isThermallyThrottled)
                            .tag(SidebarItem.meeting(meeting.id))
                    }
                }
            }
        }
        .searchable(text: $ui.search, placement: .sidebar, prompt: "Search meetings")
        .overlay {
            if store.meetings.isEmpty {
                sidebarMessage("No meetings yet", "Meetings you record appear here.")
            } else if groupedMeetings.isEmpty {
                sidebarMessage("No results", "No meeting title matches “\(ui.search)”.")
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

    /// Meetings matching the search, in sections like Finder's: Today,
    /// Yesterday, Previous 7 Days, Previous 30 Days, then one per month.
    private var groupedMeetings: [(title: String, meetings: [Meeting])] {
        let query = ui.search.trimmingCharacters(in: .whitespaces)
        var groups: [(title: String, meetings: [Meeting])] = []
        let now = Date()
        for meeting in store.meetings where query.isEmpty || meeting.title.localizedCaseInsensitiveContains(query) {
            let title = Self.section(for: meeting.startedAt, now: now)
            if groups.last?.title == title {
                groups[groups.count - 1].meetings.append(meeting)
            } else {
                groups.append((title, [meeting]))
            }
        }
        return groups
    }

    private static func section(for date: Date?, now: Date) -> String {
        guard let date else { return "Undated" }
        let calendar = Calendar.current
        if calendar.isDateInToday(date) { return "Today" }
        if calendar.isDateInYesterday(date) { return "Yesterday" }
        let today = calendar.startOfDay(for: now)
        if date >= calendar.date(byAdding: .day, value: -7, to: today)! { return "Previous 7 Days" }
        if date >= calendar.date(byAdding: .day, value: -30, to: today)! { return "Previous 30 Days" }
        return date.formatted(.dateTime.month(.wide).year())
    }

    private func sidebarMessage(_ title: String, _ detail: String) -> some View {
        VStack(spacing: 4) {
            Text(title).font(.headline)
            Text(detail).font(.callout).foregroundStyle(.secondary).multilineTextAlignment(.center)
        }
        .padding()
        .padding(.top, 60)
        .frame(maxHeight: .infinity, alignment: .top)
    }

    private var placeholder: some View {
        Text("Select a meeting").foregroundStyle(.secondary)
            .frame(maxWidth: .infinity, maxHeight: .infinity)
    }

    private func applyPinned() {
        DispatchQueue.main.async {
            // A floating window would sit on top of whatever is being shared.
            let floating = preferences.pinned && !preferences.discreet
            // Only app windows: NSApp.windows also holds the menu bar extra's.
            NSApp.windows.filter(\.canBecomeMain).forEach { $0.level = floating ? .floating : .normal }
        }
    }
}

struct SidebarRow: View {
    @EnvironmentObject private var store: MeetingStore
    let meeting: Meeting
    let isThermallyThrottled: Bool

    var body: some View {
        HStack(spacing: 10) {
            status
                .frame(width: 18)
            VStack(alignment: .leading, spacing: 2) {
                Text(meeting.title).lineLimit(1)
                Text(subtitle)
                    .font(.caption)
                    .foregroundStyle(store.failures[meeting.id] != nil ? AnyShapeStyle(.orange) : AnyShapeStyle(.secondary))
                    .lineLimit(1)
            }
        }
        .padding(.vertical, 3)
        .contextMenu {
            Button("Open Folder") { store.openFolder(meeting) }
            Button("Open in VS Code") { store.openInVSCode(meeting) }
            Button("Copy Folder Path") { store.copyFolderPath(meeting) }
        }
    }

    /// One icon tells how far the meeting got: recorded, transcribed, summarized.
    @ViewBuilder
    private var status: some View {
        if store.recordingFolder == meeting.id {
            Image(systemName: "record.circle.fill")
                .foregroundStyle(Theme.recording)
                .symbolEffect(.pulse, options: .repeating, isActive: !isThermallyThrottled)
                .help("Recording")
        } else if store.isQueued(meeting) {
            Image(systemName: "clock").foregroundStyle(.secondary).help("Waiting to transcribe")
        } else if store.jobs[meeting.id] != nil {
            ProgressView().controlSize(.small).scaleEffect(0.7)
        } else if store.failures[meeting.id] != nil {
            Image(systemName: "exclamationmark.triangle.fill").foregroundStyle(.orange).help("The last job failed")
        } else if meeting.hasSummary {
            Image(systemName: "sparkles").foregroundStyle(Theme.accent).help("Summarized")
        } else if meeting.hasTranscript {
            Image(systemName: "text.alignleft").foregroundStyle(.secondary).help("Transcribed")
        } else if meeting.hasAudio {
            Image(systemName: "waveform").foregroundStyle(.secondary).help("Not transcribed yet")
        } else {
            Image(systemName: "doc").foregroundStyle(.tertiary).help("No audio or transcript")
        }
    }

    private var subtitle: String {
        if let step = store.jobs[meeting.id] { return step }
        if store.failures[meeting.id] != nil { return "Failed" }
        if store.recordingFolder == meeting.id { return "Recording" }
        guard let date = meeting.startedAt else { return "" }
        let calendar = Calendar.current
        let when = calendar.isDateInToday(date) || calendar.isDateInYesterday(date)
            ? date.formatted(date: .omitted, time: .shortened)
            : date.formatted(.dateTime.day().month(.abbreviated).hour().minute())
        var parts = [when]
        if let duration = meeting.duration { parts.append(formatDuration(duration)) }
        if !meeting.hasTranscript && meeting.hasAudio { parts.append("Not transcribed") }
        return parts.joined(separator: " · ")
    }
}

struct SettingsView: View {
    @EnvironmentObject private var preferences: Preferences
    @EnvironmentObject private var store: MeetingStore

    var body: some View {
        VStack(spacing: 0) {
            general
            if !store.types.isEmpty {
                Divider()
                MeetingTypesView()
            }
        }
        // The divider takes all the width it is offered.
        .frame(width: 420)
        // All the height the texts need, or they are cut to one line.
        .fixedSize(horizontal: false, vertical: true)
    }

    private var general: some View {
        Form {
            Toggle("Keep audio after transcribing", isOn: $preferences.keepAudio)
            Text("Off by default: audio is deleted once the transcript exists (~230 MB per hour). Keep it if you want to transcribe again later.")
                .font(.caption)
                .foregroundStyle(.secondary)
            Toggle("Keep window on top of other apps", isOn: $preferences.pinned)
                .disabled(preferences.discreet)
            Toggle("Discreet mode", isOn: $preferences.discreet)
            Text("For sharing your screen. Hides the menu bar icon and the Dock badge, and hides the window when a recording starts. Start and stop from the Dock icon's menu. macOS still shows its own microphone indicator, which no app can hide.")
                .font(.caption)
                .foregroundStyle(.secondary)
        }
        .padding(20)
        .frame(width: 420)
    }
}

final class MeetingTypesState: ObservableObject {
    @Published var renaming: String?
    @Published var newName = ""
    @Published var merging: Merge?

    struct Merge {
        let from: String
        let into: String
    }
}

/// The types the meetings have, to rename or merge.
struct MeetingTypesView: View {
    @EnvironmentObject private var store: MeetingStore
    @StateObject private var state = MeetingTypesState()

    var body: some View {
        let types = store.types
        VStack(alignment: .leading, spacing: 8) {
            Text("Meeting types").font(.headline)
            Text("Summarize finds each meeting's type and reuses these. Merge the ones that mean the same.")
                .font(.caption)
                .foregroundStyle(.secondary)
            ScrollView {
                VStack(spacing: 0) {
                    ForEach(types, id: \.name) { type in
                        row(type.name, count: type.count, others: types.map(\.name).filter { $0 != type.name })
                    }
                }
            }
            // A scroll view takes all the height it is offered.
            .frame(height: min(CGFloat(types.count) * Self.rowHeight, 7.5 * Self.rowHeight))
        }
        .padding(20)
        .frame(width: 420, alignment: .leading)
        .onAppear { store.refresh() }
        .alert("Rename “\(state.renaming ?? "")”", isPresented: isPresented(\.renaming),
               presenting: state.renaming) { old in
            TextField("Name", text: $state.newName)
            Button("Rename") { rename(old) }
            Button("Cancel", role: .cancel) {}
        }
        .confirmationDialog("Merge “\(state.merging?.from ?? "")” into “\(state.merging?.into ?? "")”?",
                            isPresented: isPresented(\.merging), presenting: state.merging) { merge in
            Button("Merge") { store.renameType(merge.from, to: merge.into) }
        } message: { merge in
            Text("Every “\(merge.from)” meeting becomes “\(merge.into)”. They can't be told apart again afterwards.")
        }
    }

    private static let rowHeight: CGFloat = 28

    private func row(_ name: String, count: Int, others: [String]) -> some View {
        HStack {
            Text(name).lineLimit(1)
            Spacer()
            Text(count == 1 ? "1 meeting" : "\(count) meetings").foregroundStyle(.secondary)
            Menu {
                Button("Rename…") {
                    state.newName = name
                    state.renaming = name
                }
                Menu("Merge Into") {
                    ForEach(others, id: \.self) { other in
                        Button(other) { state.merging = .init(from: name, into: other) }
                    }
                }
                .disabled(others.isEmpty)
            } label: {
                Image(systemName: "ellipsis.circle")
            }
            .menuStyle(.borderlessButton)
            .menuIndicator(.hidden)
            .fixedSize()
            .help("Rename or merge")
        }
        .frame(height: Self.rowHeight)
    }

    private func rename(_ old: String) {
        let name = MeetingType.tidy(state.newName)
        if let other = store.types.first(where: { $0.name != old && MeetingType.isSame($0.name, name) })?.name {
            // Once the alert is gone: one dialog can't open over another that is closing.
            DispatchQueue.main.async { state.merging = .init(from: old, into: other) }
        } else {
            store.renameType(old, to: name)
        }
    }

    private func isPresented<Value>(_ value: ReferenceWritableKeyPath<MeetingTypesState, Value?>) -> Binding<Bool> {
        Binding(get: { state[keyPath: value] != nil }, set: { if !$0 { state[keyPath: value] = nil } })
    }
}
