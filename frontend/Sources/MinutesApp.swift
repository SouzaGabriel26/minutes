import SwiftUI

@main
struct MinutesApp: App {
    @StateObject private var store: MeetingStore
    @StateObject private var session: MeetingSession
    @StateObject private var chats: ChatStore
    @StateObject private var health: SystemHealth
    @StateObject private var glimpses = Glimpses()
    @StateObject private var ui = ViewState()
    @StateObject private var preferences = Preferences.shared
    @NSApplicationDelegateAdaptor(AppDelegate.self) private var appDelegate

    init() {
        let store = MeetingStore()
        let health = SystemHealth()
        let session = MeetingSession(store: store, health: health)
        let chats = ChatStore()
        store.onDeleted = { [weak chats] in chats?.deleteChatsOfDeletedMeetings() }
        _store = StateObject(wrappedValue: store)
        _session = StateObject(wrappedValue: session)
        _health = StateObject(wrappedValue: health)
        _chats = StateObject(wrappedValue: chats)
        AppDelegate.session = session
        AppDelegate.store = store
        AppDelegate.chats = chats
    }

    var body: some Scene {
        Window("Minutes", id: "main") {
            ContentView(ui: ui)
                .environmentObject(store)
                .environmentObject(store.search)
                .environmentObject(session)
                .environmentObject(chats)
                .environmentObject(health)
                .environmentObject(glimpses)
                .environmentObject(preferences)
                .frame(minWidth: 760, minHeight: 480)
                .tint(Theme.accent)
                .onAppear { health.start() }
        }
        .defaultSize(width: 1120, height: 752)
        // Every page has its title on it. The window's own still names it in Mission Control.
        .windowToolbarStyle(.unified(showsTitle: false))

        Settings {
            SettingsView()
                .environmentObject(preferences)
                .environmentObject(store)
                .tint(Theme.accent)
        }

        MenuBarExtra(isInserted: Binding(get: { !preferences.discreet }, set: { _ in })) {
            MenuBarContent().environmentObject(session)
        } label: {
            MenuBarIcon(session: session)
        }
    }
}

enum SidebarItem: Hashable {
    case home
    case chats
    case meeting(String)
}

/// Plain @State needs the SwiftUIMacros plugin, which only ships with Xcode.
final class ViewState: ObservableObject {
    @Published var selection: SidebarItem? = .home
    @Published var search = ""
    @Published var healthExpanded = false
    /// The question typed on Home.
    let question = Draft()
    /// The conversation open in Chats; nil shows the list. Kept while a citation is
    /// being read, so Chats goes back to it.
    @Published var conversation: UUID? {
        didSet { if conversation != oldValue { followUp.text = "" } }  // it was meant for the other one
    }
    /// The question typed in Chats, kept like the conversation is.
    let followUp = Draft()
    /// The moment a citation opened its meeting at, until another item is selected.
    @Published var moment: Moment?
    /// The chat next to a meeting. It stays open from one meeting to the next.
    @Published var isMeetingChatOpen = false
    /// The question typed on each meeting, by its id.
    private var meetingQuestions: [String: Draft] = [:]
    /// When something last put the user in front of the question field, to focus it.
    @Published private(set) var questionFocus = Date.distantPast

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

    func question(in meeting: Meeting) -> Draft {
        if let draft = meetingQuestions[meeting.id] { return draft }
        let draft = Draft()
        meetingQuestions[meeting.id] = draft
        return draft
    }

    func focusQuestion() { questionFocus = .now }

    /// Takes a question to the chat with every meeting, without asking it: there it may need
    /// other words.
    func takeToAsk(_ question: String) {
        conversation = nil
        followUp.text = question
        selection = .chats
        // Once Ask is on screen: the change of page takes the focus from the field.
        DispatchQueue.main.async { self.focusQuestion() }
    }
}

struct ContentView: View {
    @EnvironmentObject private var store: MeetingStore
    @EnvironmentObject private var session: MeetingSession
    @EnvironmentObject private var health: SystemHealth
    @EnvironmentObject private var preferences: Preferences
    @ObservedObject var ui: ViewState

    var body: some View {
        NavigationSplitView {
            Sidebar(ui: ui)
                .navigationSplitViewColumnWidth(min: 210, ideal: 240)
        } detail: {
            detail
                .frame(maxWidth: .infinity, maxHeight: .infinity)
                .background(Color(nsColor: .textBackgroundColor))
                .overlay {
                    GeometryReader { page in
                        CapsuleBar(ui: ui, width: page.size.width)
                            .frame(maxHeight: .infinity, alignment: .bottom)
                    }
                }
                .safeAreaInset(edge: .top, spacing: 0) {
                    if case .failed(let message) = session.state { failure(message) }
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
                }
        }
        .onAppear {
            applyPinned()
            MiniRecorder.shared.connect(session: session, health: health)
            // macOS focuses the first text field it finds. Start unfocused; a click edits.
            DispatchQueue.main.async { NSApp.keyWindow?.makeFirstResponder(nil) }
        }
        .onChange(of: preferences.pinned) { applyPinned() }
        .onChange(of: preferences.discreet) { applyPinned() }
        .onChange(of: ui.selection) {
            if let moment = ui.moment, ui.selection != .meeting(moment.meeting) { ui.moment = nil }
        }
        // Start and Stop can come from the menu bar or the Dock too. Recording opens its
        // meeting, which stays open once it is saved.
        .onChange(of: store.recordingFolder) { stopped, now in
            if let now {
                ui.selection = .meeting(now)
            } else if let stopped, [nil, .home, .meeting(stopped)].contains(ui.selection) {
                ui.selection = .meeting(store.lastRecorded ?? stopped)
            }
        }
    }

    @ViewBuilder
    private var detail: some View {
        switch ui.selection {
        case .meeting(let id) where id == store.recordingFolder:
            RecorderView(ui: ui)
        case .meeting(let id):
            if let meeting = store.meetings.first(where: { $0.id == id }) {
                // Checked here too: the moment is cleared only after the selection's update.
                MeetingDetailView(meeting: meeting, moment: ui.moment.flatMap { $0.meeting == id ? $0 : nil },
                                  ui: ui, isChatOpen: $ui.isMeetingChatOpen) { ui.selection = .home }
                    .id(meeting.id)
            } else {
                HomeView(ui: ui)
            }
        case .chats:
            ChatsView(ui: ui)
        case .home, nil:
            HomeView(ui: ui)
        }
    }

    private func failure(_ message: String) -> some View {
        HStack(alignment: .firstTextBaseline, spacing: 10) {
            Image(systemName: "exclamationmark.triangle.fill").foregroundStyle(Theme.warning)
            Text(message).textSelection(.enabled)
            Spacer()
            Button("Dismiss") { session.dismissError() }.buttonStyle(PillButtonStyle(height: 26))
        }
        .padding(.horizontal, 20)
        .padding(.vertical, 10)
        .background(Theme.warning.opacity(0.12))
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

struct SettingsView: View {
    @EnvironmentObject private var preferences: Preferences
    @EnvironmentObject private var store: MeetingStore

    var body: some View {
        VStack(spacing: 0) {
            general
            if !store.types.isEmpty {
                MeetingTypesView()
            }
        }
        // The divider takes all the width it is offered.
        .frame(width: 460)
        // All the height the texts need, or they are cut to one line.
        .fixedSize(horizontal: false, vertical: true)
    }

    private var general: some View {
        Form {
            Section {
                Picker("Appearance", selection: $preferences.appearance) {
                    ForEach(Appearance.allCases) { Text($0.label).tag($0) }
                }
            }
            Section {
                Toggle("Keep audio after transcribing", isOn: $preferences.keepAudio)
                Text("Off by default: audio is deleted once the transcript exists (~230 MB per hour). Keep it if you want to transcribe again later.")
                    .font(.detail)
                    .foregroundStyle(.secondary)
            }
            Section {
                Toggle("Transcribe during the meeting", isOn: $preferences.transcribeEarly)
                Text("Off by default. Each part of about 5 minutes is transcribed soon after it is recorded, so little is left after you stop. It uses the Mac for about a minute each time, and waits when memory is short, the Mac is warm or Low Power Mode is on.")
                    .font(.detail)
                    .foregroundStyle(.secondary)
            }
            Section {
                Toggle("Keep window on top of other apps", isOn: $preferences.pinned)
                    .disabled(preferences.discreet)
            }
            Section {
                Toggle("Discreet mode", isOn: $preferences.discreet)
                Text("For sharing your screen. Hides the menu bar icon and the Dock badge, and hides the window when a recording starts. Start and stop from the Dock icon's menu. macOS still shows its own microphone indicator, which no app can hide.")
                    .font(.detail)
                    .foregroundStyle(.secondary)
            }
        }
        .formStyle(.grouped)
        .scrollDisabled(true)
        .fixedSize(horizontal: false, vertical: true)
        .frame(width: 460)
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
            Text("Meeting types").fontWeight(.semibold)
            Text("Summarize finds each meeting's type and reuses these. Merge the ones that mean the same.")
                .font(.detail)
                .fixedSize(horizontal: false, vertical: true)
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
        .padding(.horizontal, 28)
        .padding(.bottom, 24)
        .frame(width: 460, alignment: .leading)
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
                Image(systemName: "ellipsis").frame(width: 24, height: 24).contentShape(Rectangle())
            }
            .menuStyle(.button)
            .buttonStyle(.plain)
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
