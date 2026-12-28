import AppKit
import Combine
import SwiftUI

/// Start and Stop without opening the window: the menu bar extra and the Dock
/// menu both drive the same MeetingSession.

struct MenuBarContent: View {
    @EnvironmentObject private var session: MeetingSession
    @Environment(\.openWindow) private var openWindow

    var body: some View {
        if case .recording(let since) = session.state {
            Text("Recording “\(session.displayTitle)” since \(since.formatted(date: .omitted, time: .shortened))")
            Button("Stop Recording") { session.stop() }
                .keyboardShortcut(".", modifiers: .command)
        } else {
            Button("Start Recording") { Task { await session.start() } }
        }
        Divider()
        Button("Open Minutes") {
            openWindow(id: "main")
            NSApp.activate(ignoringOtherApps: true)
        }
    }
}

/// The app's mark, on red while recording.
struct MenuBarIcon: View {
    @ObservedObject var session: MeetingSession

    var body: some View {
        Image(nsImage: session.isRecording ? Self.recording : Self.idle)
    }

    private static let idle = BrandMark.image(recording: false)
    private static let recording = BrandMark.image(recording: true)
}

/// The Dock icon's menu and its recording badge.
@MainActor
final class AppDelegate: NSObject, NSApplicationDelegate {
    /// Set by MinutesApp's init, which owns the session and runs before launch ends.
    static var session: MeetingSession?
    static var store: MeetingStore?
    static var chats: ChatStore?
    private var session: MeetingSession? { Self.session }
    private var subscriptions: Set<AnyCancellable> = []

    func applicationDidFinishLaunching(_ notification: Notification) {
        Preferences.shared.appearance.apply()
        DistributedNotificationCenter.default()
            .publisher(for: Notification.Name("AppleInterfaceThemeChangedNotification"))
            .delay(for: .seconds(0.3), scheduler: DispatchQueue.main)  // the app's own look changes after it
            .sink { _ in MainActor.assumeIsolated { Preferences.shared.appearance.apply() } }
            .store(in: &subscriptions)
        observe()
    }

    /// The menu bar and Dock controls work with the window closed, and closing
    /// it mid-meeting must not end the recording.
    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool {
        false
    }

    /// The Dock icon opens the window, also from the small recorder, which macOS counts as one.
    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows: Bool) -> Bool {
        MiniRecorder.shared.expand()
        return true
    }

    /// Quitting mid-meeting (⌘Q, logging out) stops like the Stop button:
    /// the open files are closed, and the notes and end time are saved.
    func applicationWillTerminate(_ notification: Notification) {
        Self.store?.prepareToQuit()
        Self.chats?.prepareToQuit()
        session?.stop()
    }

    func applicationDockMenu(_ sender: NSApplication) -> NSMenu? {
        guard let session else { return nil }
        let menu = NSMenu()
        if session.isRecording {
            menu.addItem(item("Stop Recording", #selector(stopRecording)))
        } else {
            menu.addItem(item("Start Recording", #selector(startRecording)))
        }
        menu.addItem(.separator())
        let discreet = item("Discreet Mode", #selector(toggleDiscreet))
        discreet.state = Preferences.shared.discreet ? .on : .off
        menu.addItem(discreet)
        return menu
    }

    private func item(_ title: String, _ action: Selector) -> NSMenuItem {
        let item = NSMenuItem(title: title, action: action, keyEquivalent: "")
        item.target = self
        return item
    }

    @objc private func startRecording() {
        Task { await session?.start() }
    }

    @objc private func stopRecording() {
        session?.stop()
    }

    @objc private func toggleDiscreet() {
        Preferences.shared.discreet.toggle()
    }

    private func observe() {
        subscriptions = []
        guard let session else { return }
        let preferences = Preferences.shared
        session.$state.combineLatest(preferences.$discreet)
            .sink { state, discreet in
                let recording: Bool
                if case .recording = state { recording = true } else { recording = false }
                NSApp.dockTile.badgeLabel = recording && !discreet ? "REC" : nil
            }
            .store(in: &subscriptions)

        // In discreet mode, get the window off the screen as soon as recording
        // starts. The app stays in the Dock; clicking it brings the window back.
        session.$state
            .map { if case .recording = $0 { return true } else { return false } }
            .removeDuplicates()
            .sink { recording in
                if recording && preferences.discreet { NSApp.hide(nil) }
            }
            .store(in: &subscriptions)

        // Best effort: ask macOS to leave the windows out of screenshots and
        // screen sharing. Since macOS 15.4 ScreenCaptureKit, which Meet, Zoom
        // and Teams use, ignores this, so hiding the window is the real defense.
        preferences.$discreet
            .sink { discreet in
                DispatchQueue.main.async {
                    NSApp.windows.filter(\.canBecomeMain).forEach { $0.sharingType = discreet ? .none : .readOnly }
                }
            }
            .store(in: &subscriptions)
        NotificationCenter.default.publisher(for: NSWindow.didBecomeKeyNotification)
            .compactMap { $0.object as? NSWindow }
            .filter(\.canBecomeMain)
            .sink { window in
                window.sharingType = preferences.discreet ? .none : .readOnly
                // A window opened after the pin was set (Settings) starts at the
                // normal level and would open behind the floating main window.
                window.level = preferences.pinned && !preferences.discreet ? .floating : .normal
            }
            .store(in: &subscriptions)
    }
}
