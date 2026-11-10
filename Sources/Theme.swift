import SwiftUI

/// The few colors the app uses beyond the system ones. Without Xcode there is
/// no asset catalog, so they live in code.
enum Theme {
    /// Matches the blue-violet of the app icon.
    static let accent = Color(red: 0.38, green: 0.42, blue: 0.96)
    static let recording = Color.red

    /// "You" (and "Me", from transcripts made before voices were told apart) is
    /// blue, "Them" orange, and each "Them (Speaker n)" gets its own color.
    static func color(forSpeaker speaker: String) -> Color {
        if speaker == "You" || speaker == "Me" { return .blue }
        guard let number = speakerNumber(speaker) else { return .orange }
        // Not orange: lines whose voice is unknown stay plain "Them" next to them.
        let palette: [Color] = [.green, .pink, .teal, .purple, .brown, .indigo, .mint, .cyan]
        return palette[(number - 1) % palette.count]
    }

    /// 2 for "Them (Speaker 2)", nil for any other label.
    static func speakerNumber(_ speaker: String) -> Int? {
        guard let match = speaker.firstMatch(of: #/\(Speaker (\d+)\)$/#), let number = Int(match.1),
              number > 0 else { return nil }
        return number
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
