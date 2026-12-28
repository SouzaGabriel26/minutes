import AppKit
import Combine
import SwiftUI

/// The recorder as a small panel over other apps, in place of the main window. The two are
/// never on screen together: whatever opens the window (the Dock, the menu bar) closes it.
@MainActor
final class MiniRecorder {
    static let shared = MiniRecorder()

    private var panel: NSPanel?
    private var session: MeetingSession?
    private var health: SystemHealth?
    private var subscriptions: Set<AnyCancellable> = []

    func connect(session: MeetingSession, health: SystemHealth) {
        guard self.session == nil else { return }
        self.session = session
        self.health = health
        session.$state
            .map { if case .recording = $0 { return true } else { return false } }
            .removeDuplicates()
            // The meeting that was just saved is in the window.
            .sink { [weak self] recording in if !recording { self?.expand() } }
            .store(in: &subscriptions)
        // Nothing of the app stays over what is being shared.
        Preferences.shared.$discreet
            .sink { [weak self] discreet in if discreet { self?.close() } }
            .store(in: &subscriptions)
        NotificationCenter.default.publisher(for: NSWindow.didBecomeMainNotification)
            .filter { Self.isMain($0.object as? NSWindow) }
            .sink { [weak self] _ in self?.close() }
            .store(in: &subscriptions)
    }

    func show() {
        guard panel == nil, let session, let health, session.isRecording else { return }
        let window = Self.mainWindow
        let view = FirstClickView(rootView: AnyView(MiniRecorderView().environmentObject(session).environmentObject(health)))
        let panel = FloatingPanel(contentRect: NSRect(origin: .zero, size: MiniRecorderView.size),
                                  styleMask: [.borderless, .nonactivatingPanel], backing: .buffered, defer: false)
        panel.contentView = view
        panel.isOpaque = false
        panel.backgroundColor = .clear
        panel.level = .floating
        panel.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary]
        panel.isMovableByWindowBackground = true
        panel.hidesOnDeactivate = false
        panel.isReleasedWhenClosed = false
        if let screen = (window?.screen ?? NSScreen.main)?.visibleFrame {
            panel.setFrameOrigin(NSPoint(x: screen.maxX - panel.frame.width - 24, y: screen.minY + 24))
        }
        self.panel = panel
        window?.orderOut(nil)
        panel.orderFrontRegardless()
    }

    /// Back to the window.
    func expand() {
        guard panel != nil else { return }
        close()
        Self.mainWindow?.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
    }

    private func close() {
        panel?.close()
        panel = nil
    }

    /// Hidden or not.
    private static var mainWindow: NSWindow? { NSApp.windows.first(where: isMain) }

    /// Settings can be AppKit's main window too, so go by the scene's id.
    private static func isMain(_ window: NSWindow?) -> Bool {
        window?.identifier?.rawValue.hasPrefix("main") == true
    }
}

/// Takes typing without bringing the app to the front.
private final class FloatingPanel: NSPanel {
    override var canBecomeKey: Bool { true }
    override var canBecomeMain: Bool { false }
}

/// The first click on a panel that isn't key presses its button.
private final class FirstClickView: NSHostingView<AnyView> {
    override func acceptsFirstMouse(for event: NSEvent?) -> Bool { true }
}

private struct MiniRecorderView: View {
    static let size = NSSize(width: 470, height: 58)

    @EnvironmentObject private var session: MeetingSession

    var body: some View {
        HStack(spacing: 10) {
            Button { session.stop() } label: {
                Label { Text("Stop recording") } icon: { RecordGlyph(isRecording: true) }
            }
            .buttonStyle(IconButtonStyle(size: 42, fill: Theme.recording, tint: .white))
            .keyboardShortcut(".", modifiers: .command)
            .help("Stop recording (⌘.)")
            if case .recording(let since) = session.state {
                RecordingClock(since: since).font(.system(size: 16, weight: .semibold))
            }
            LiveWave().frame(width: 100, height: 36)
            Divider().frame(height: 24)
            MiniNoteField(draft: session.draft) { session.addDraft() }
            Button { MiniRecorder.shared.expand() } label: {
                Label("Back to Minutes", systemImage: "arrow.up.left.and.arrow.down.right")
            }
            .buttonStyle(IconButtonStyle(size: 36))
            .help("Back to Minutes")
        }
        .padding(8)
        .frame(width: Self.size.width, height: Self.size.height)
        .glass(cornerRadius: 29, shadow: false)
        .tint(Theme.accent)
    }
}

/// One line: the panel doesn't grow.
private struct MiniNoteField: View {
    @ObservedObject var draft: Draft
    let onSubmit: () -> Void

    var body: some View {
        TextField("Add a note", text: $draft.text)
            .textFieldStyle(.plain)
            .font(.reading)
            .onSubmit(onSubmit)
    }
}
