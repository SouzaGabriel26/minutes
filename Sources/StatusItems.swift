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

/// A waveform when idle; a red record symbol while recording. Menu bar images
/// are templates (drawn in the menu bar's color) unless marked otherwise.
struct MenuBarIcon: View {
    @ObservedObject var session: MeetingSession

    var body: some View {
        if session.isRecording, let image = Self.recordingImage {
            Image(nsImage: image)
        } else {
            Image(systemName: "waveform")
        }
    }

    private static let recordingImage: NSImage? = {
        let configuration = NSImage.SymbolConfiguration(paletteColors: [.systemRed])
        let image = NSImage(systemSymbolName: "record.circle.fill", accessibilityDescription: "Recording")?
            .withSymbolConfiguration(configuration)
        image?.isTemplate = false
        return image
    }()
}

/// The Dock icon's menu and its recording badge.
@MainActor
final class AppDelegate: NSObject, NSApplicationDelegate {
    /// Set by MinutesApp's init, which owns the session and runs before launch ends.
    static var session: MeetingSession?
    private var session: MeetingSession? { Self.session }
    private var subscriptions: Set<AnyCancellable> = []

    func applicationDidFinishLaunching(_ notification: Notification) {
        observe()
    }

    /// The menu bar and Dock controls work with the window closed, and closing
    /// it mid-meeting must not end the recording.
    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool {
        false
    }

    func applicationDockMenu(_ sender: NSApplication) -> NSMenu? {
        guard let session else { return nil }
        let menu = NSMenu()
        if session.isRecording {
            menu.addItem(item("Stop Recording", #selector(stopRecording)))
        } else {
            menu.addItem(item("Start Recording", #selector(startRecording)))
        }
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

    private func observe() {
        subscriptions = []
        session?.$state
            .sink { state in
                if case .recording = state {
                    NSApp.dockTile.badgeLabel = "REC"
                } else {
                    NSApp.dockTile.badgeLabel = nil
                }
            }
            .store(in: &subscriptions)
    }
}
