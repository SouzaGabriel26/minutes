import AppKit
import SwiftUI

/// The design system's values: colors, type and motion (docs/design-system.md). Without
/// Xcode there is no asset catalog, so they live in code. Everything not here comes from
/// macOS: text, separators and window materials are the system's.
enum Theme {
    /// You, links, and what is selected.
    static let accent = Color(light: 0x1769E0, dark: 0x74ADFF)
    /// Only for recording: nothing else in the app is red, except a failing Mac.
    static let recording = Color(light: 0xE2332C, dark: 0xE5443C)
    static let warning = Color(light: 0xB25A00, dark: 0xFFB054)
    static let success = Color(light: 0x0B7A6B, dark: 0x5FCDBB)
    /// Text and symbols on a filled speaker or accent color, which is light in dark mode.
    static let onFill = Color(light: 0xFFFFFF, dark: 0x16181C)

    /// What sits on the page: chips, fields, source cards.
    static let fill = Color.primary.opacity(0.05)
    static let fillStrong = Color.primary.opacity(0.09)
    static let selection = accent.opacity(0.14)

    /// "You" (and "Me", from transcripts made before voices were told apart) is
    /// blue, "Them" orange, and each "Them (Speaker n)" gets its own color.
    static func color(forSpeaker speaker: String) -> Color {
        if speaker == "You" || speaker == "Me" { return accent }
        guard let number = speakerNumber(speaker) else { return them }
        // Not orange: lines whose voice is unknown stay plain "Them" next to them.
        return voices[(number - 1) % voices.count]
    }

    static let them = Color(light: 0xC4530A, dark: 0xFF9D57)
    private static let voices = [
        Color(light: 0x0B7A6B, dark: 0x5FCDBB),  // teal
        Color(light: 0x8A4FC0, dark: 0xC59BF0),  // purple
        Color(light: 0xB8336E, dark: 0xF48FB8),  // pink
        Color(light: 0x7A6200, dark: 0xDCC25A),  // gold
        Color(light: 0x3F7D20, dark: 0x9BD37C),  // green
        Color(light: 0x4C52C4, dark: 0xA3A8FF),  // indigo
        Color(light: 0x8A5A3C, dark: 0xD9AB8C),  // brown
        Color(light: 0x0E7490, dark: 0x6CCDE6),  // cyan
    ]

    /// 2 for "Them (Speaker 2)", nil for any other label.
    static func speakerNumber(_ speaker: String) -> Int? {
        guard let match = speaker.firstMatch(of: #/\(Speaker (\d+)\)$/#), let number = Int(match.1),
              number > 0 else { return nil }
        return number
    }

    /// The widest a page's text gets.
    static let pageWidth: CGFloat = 680
    /// Room at the end of every page for the capsule that floats over it.
    static let capsuleClearance: CGFloat = 116
}

extension Font {
    static let pageTitle = Font.system(size: 28, weight: .bold)
    static let sectionTitle = Font.system(size: 17, weight: .bold)
    /// The first paragraph of a summary.
    static let lead = Font.system(size: 17)
    static let reading = Font.system(size: 15)
    static let rowTitle = Font.system(size: 15, weight: .semibold)
    /// Small and gray: dates, durations, hints.
    static let detail = Font.system(size: 12)
}

/// How things move. Use them with `motion(_:value:)`, which honors Reduce Motion.
enum Motion {
    /// Feedback under the pointer: over before it is noticed.
    static let hover = Animation.easeOut(duration: 0.12)
    /// One thing replacing another in the same place.
    static let swap = Animation.easeInOut(duration: 0.18)
    /// The capsule changing shape.
    static let morph = Animation.spring(duration: 0.38, bounce: 0.18)
}

private struct MotionModifier<Value: Equatable>: ViewModifier {
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    let animation: Animation
    let value: Value

    func body(content: Content) -> some View {
        content.animation(reduceMotion ? nil : animation, value: value)
    }
}

extension View {
    func motion<Value: Equatable>(_ animation: Animation, value: Value) -> some View {
        modifier(MotionModifier(animation: animation, value: value))
    }
}

extension Color {
    init(light: UInt32, dark: UInt32) {
        self.init(nsColor: NSColor(name: nil) { appearance in
            NSColor(hex: appearance.bestMatch(from: [.aqua, .darkAqua]) == .darkAqua ? dark : light)
        })
    }
}

extension NSColor {
    convenience init(hex: UInt32) {
        self.init(srgbRed: CGFloat(hex >> 16 & 0xFF) / 255, green: CGFloat(hex >> 8 & 0xFF) / 255,
                  blue: CGFloat(hex & 0xFF) / 255, alpha: 1)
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
