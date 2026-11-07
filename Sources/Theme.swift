import SwiftUI

/// The few colors the app uses beyond the system ones. Without Xcode there is
/// no asset catalog, so they live in code.
enum Theme {
    /// Matches the blue-violet of the app icon.
    static let accent = Color(red: 0.38, green: 0.42, blue: 0.96)
    static let recording = Color.red

    static func color(forSpeaker speaker: String) -> Color {
        speaker == "Me" ? .blue : .orange
    }
}

/// The round Start / Stop button of the recorder.
struct RecordButtonStyle: ButtonStyle {
    let isRecording: Bool

    func makeBody(configuration: Configuration) -> some View {
        ZStack {
            Circle()
                .fill(.background)
                .shadow(color: .black.opacity(0.15), radius: 6, y: 2)
            Circle()
                .strokeBorder(.quaternary, lineWidth: 3)
            // A dot to start, a rounded square to stop, like Voice Memos.
            RoundedRectangle(cornerRadius: isRecording ? 6 : 30)
                .fill(Theme.recording)
                .frame(width: isRecording ? 26 : 50, height: isRecording ? 26 : 50)
        }
        .frame(width: 64, height: 64)
        .scaleEffect(configuration.isPressed ? 0.92 : 1)
        .animation(.spring(duration: 0.25), value: configuration.isPressed)
        .animation(.spring(duration: 0.35), value: isRecording)
        .contentShape(Circle())
        // The shapes replace the label, so VoiceOver needs it spelled out.
        .accessibilityElement()
        .accessibilityLabel(isRecording ? "Stop recording" : "Start recording")
        .accessibilityAddTraits(.isButton)
    }
}
