import AVFoundation
import SwiftUI

/// The meeting being recorded: its title and language, where the sound comes from, and the
/// notes. Stop, the levels and the note field are in the capsule.
struct RecorderView: View {
    @EnvironmentObject private var session: MeetingSession
    @EnvironmentObject private var store: MeetingStore
    @EnvironmentObject private var health: SystemHealth
    @EnvironmentObject private var preferences: Preferences
    @ObservedObject var ui: ViewState

    var body: some View {
        ScrollViewReader { proxy in
            ScrollView {
                VStack(alignment: .leading, spacing: 0) {
                    TextField("Untitled meeting", text: $session.title)
                        .textFieldStyle(.plain)
                        .font(.pageTitle)
                    sources.padding(.top, 10)
                    HStack(spacing: 16) {
                        if let meeting = store.meetings.first(where: { $0.id == store.recordingFolder }) {
                            PeopleButton(meeting: meeting)
                        }
                        // Here and not above, where the smallest window has no room left.
                        if let label = health.pressureLabel { pressure(label).lineLimit(1).fixedSize() }
                    }
                    .padding(.top, 8)
                    notes.padding(.top, 28)
                }
                .frame(maxWidth: Theme.pageWidth, alignment: .leading)
                .padding(.horizontal, 40)
                .padding(.top, 20)
                .frame(maxWidth: .infinity)
                // The new note stops above the capsule, not behind it.
                Color.clear.frame(height: Theme.capsuleClearance).id(Self.end)
            }
            .onChange(of: session.notes.count) { proxy.scrollTo(Self.end, anchor: .bottom) }
        }
        .background(alignment: .bottom) { glow }
        // The title shows in the Dock menu and Mission Control.
        .navigationTitle(preferences.discreet ? "Minutes" : "Recording")
    }

    private static let end = "end"

    // MARK: - Where the sound comes from

    private var sources: some View {
        HStack(spacing: 16) {
            // Looked up now and then: it changes when a headset is plugged in.
            TimelineView(.periodic(from: .now, by: 5)) { _ in
                source("mic", "You, on \(AVCaptureDevice.default(for: .audio)?.localizedName ?? "the microphone")", Theme.accent)
            }
            source("speaker.wave.2", "Them, from this Mac", Theme.them)
            Menu {
                Picker("Language", selection: $session.language) {
                    ForEach(TranscriptLanguage.allCases) { Text($0.label).tag($0) }
                }
                .pickerStyle(.inline)
            } label: {
                HStack(spacing: 4) {
                    Text("Language: \(session.language.label)")
                    Image(systemName: "chevron.down").font(.system(size: 9, weight: .semibold))
                }
            }
            .menuStyle(.button)
            .buttonStyle(.plain)
            .fixedSize()
            .help("The language spoken in the meeting. Auto detects it from the audio.")
        }
        .foregroundStyle(.secondary)
        .lineLimit(1)
    }

    private func source(_ symbol: String, _ text: String, _ color: Color) -> some View {
        Label { Text(text) } icon: { Image(systemName: symbol).foregroundStyle(color) }
    }

    private func pressure(_ label: String) -> some View {
        let isBad = health.machinePressure >= .high
        return Button { ui.healthExpanded = true } label: {
            Label(label, systemImage: isBad ? "exclamationmark.triangle.fill" : "thermometer.medium")
                .foregroundStyle(isBad ? Theme.warning : .secondary)
        }
        .buttonStyle(.plain)
        .help("This Mac is under stress. Click for details in the sidebar.")
    }

    // MARK: - Notes

    @ViewBuilder
    private var notes: some View {
        if session.notes.isEmpty {
            Text("Write what matters as it happens. Each note keeps its time and guides the summary.")
                .font(.reading)
                .foregroundStyle(.secondary)
                .lineSpacing(3)
                .frame(maxWidth: 380, alignment: .leading)
        }
        VStack(alignment: .leading, spacing: 2) {
            ForEach(session.notes) { note in
                HoverReader { isOver in
                    HStack(alignment: .firstTextBaseline, spacing: 14) {
                        TimeChip(time: shortTime(formatElapsed(note.elapsed)))
                        Text(note.text)
                            .font(.reading)
                            .textSelection(.enabled)
                            .frame(maxWidth: .infinity, alignment: .leading)
                        Button { session.deleteNote(note) } label: {
                            Label("Delete note", systemImage: "xmark")
                        }
                        .buttonStyle(IconButtonStyle(size: 22))
                        .opacity(isOver ? 1 : 0)
                        .help("Delete note")
                    }
                    .padding(.vertical, 5)
                    .padding(.horizontal, 10)
                    .background(isOver ? Theme.fill : .clear, in: RoundedRectangle(cornerRadius: 10))
                }
                .padding(.horizontal, -10)
                .id(note.id)
                .contextMenu {
                    Button("Delete Note", role: .destructive) { session.deleteNote(note) }
                }
            }
        }
    }

    /// The two sides of the conversation, behind the capsule.
    private var glow: some View {
        HStack(spacing: -80) {
            light(Theme.accent)
            light(Theme.them)
        }
        .frame(maxWidth: 760)
        .frame(height: 220)
        .offset(y: 110)
        .allowsHitTesting(false)
        .accessibilityHidden(true)
    }

    private func light(_ color: Color) -> some View {
        EllipticalGradient(colors: [color.opacity(0.22), color.opacity(0)])
    }
}
