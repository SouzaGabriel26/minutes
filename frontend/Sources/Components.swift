import SwiftUI

/// The pieces every screen is built from (docs/design-system.md).

/// Tells its content whether the pointer is over it. A view of its own, because
/// `@State` needs the SwiftUIMacros plugin, which only ships with Xcode.
struct HoverReader<Content: View>: View {
    private final class Hover: ObservableObject {
        @Published var isOver = false
    }

    @StateObject private var hover = Hover()
    @ViewBuilder let content: (Bool) -> Content

    var body: some View {
        content(hover.isOver)
            .onHover { hover.isOver = $0 }
            .motion(Motion.hover, value: hover.isOver)
    }
}

// MARK: - Buttons

/// A button with a word on it.
struct PillButtonStyle: ButtonStyle {
    enum Kind {
        /// The one thing to do next. At most one per screen.
        case primary
        /// Record and Stop.
        case recording
        case quiet
    }

    var kind = Kind.quiet
    var height: CGFloat = 30

    func makeBody(configuration: Configuration) -> some View {
        PillButton(configuration: configuration, kind: kind, height: height)
    }
}

private struct PillButton: View {
    @Environment(\.isEnabled) private var isEnabled
    let configuration: ButtonStyleConfiguration
    let kind: PillButtonStyle.Kind
    let height: CGFloat

    var body: some View {
        HoverReader { isOver in
            configuration.label
                .font(.system(size: height > 36 ? 14 : 13, weight: .medium))
                .lineLimit(1)
                .fixedSize()
                .foregroundStyle(text)
                .padding(.horizontal, height * 0.42)
                .frame(height: height)
                .background(fill, in: Capsule())
                .overlay {
                    Capsule().fill(Color.primary.opacity(configuration.isPressed ? 0.14 : isOver && isEnabled ? 0.07 : 0))
                        .allowsHitTesting(false)
                }
                .contentShape(Capsule())
                .scaleEffect(configuration.isPressed ? 0.97 : 1)
                .opacity(isEnabled ? 1 : 0.45)
        }
        .motion(Motion.hover, value: configuration.isPressed)
    }

    private var text: Color {
        switch kind {
        case .primary: Theme.onFill
        case .recording: .white
        case .quiet: .primary
        }
    }

    private var fill: Color {
        switch kind {
        case .primary: Theme.accent
        case .recording: Theme.recording
        case .quiet: Theme.fillStrong
        }
    }
}

/// A round button with only a symbol, which needs a `.help` saying what it does.
struct IconButtonStyle: ButtonStyle {
    var size: CGFloat = 30
    var fill = Color.clear
    var tint = Color.secondary

    func makeBody(configuration: Configuration) -> some View {
        IconButton(configuration: configuration, size: size, fill: fill, tint: tint)
    }
}

private struct IconButton: View {
    @Environment(\.isEnabled) private var isEnabled
    let configuration: ButtonStyleConfiguration
    let size: CGFloat
    let fill: Color
    let tint: Color

    var body: some View {
        HoverReader { isOver in
            configuration.label
                .labelStyle(.iconOnly)
                .font(.system(size: size > 36 ? 15 : 13, weight: .medium))
                .foregroundStyle(tint)
                .frame(width: size, height: size)
                .background(fill, in: Circle())
                .overlay {
                    Circle().fill(Color.primary.opacity(configuration.isPressed ? 0.14 : isOver && isEnabled ? 0.07 : 0))
                        .allowsHitTesting(false)
                }
                .contentShape(Circle())
                .scaleEffect(configuration.isPressed ? 0.94 : 1)
                .opacity(isEnabled ? 1 : 0.45)
        }
        .motion(Motion.hover, value: configuration.isPressed)
    }
}

/// A dot to start, a rounded square to stop, like Voice Memos.
struct RecordGlyph: View {
    let isRecording: Bool

    var body: some View {
        RoundedRectangle(cornerRadius: isRecording ? 3 : 6)
            .fill(.white)
            .frame(width: 12, height: 12)
    }
}

/// A row that opens something: it lights up under the pointer.
struct RowButtonStyle: ButtonStyle {
    var cornerRadius: CGFloat = 12
    var fill = Color.clear

    func makeBody(configuration: Configuration) -> some View {
        RowButton(configuration: configuration, cornerRadius: cornerRadius, fill: fill)
    }
}

private struct RowButton: View {
    @Environment(\.isEnabled) private var isEnabled
    let configuration: ButtonStyleConfiguration
    let cornerRadius: CGFloat
    let fill: Color

    var body: some View {
        HoverReader { isOver in
            configuration.label
                .frame(maxWidth: .infinity, alignment: .leading)
                .contentShape(RoundedRectangle(cornerRadius: cornerRadius))
                .background {
                    RoundedRectangle(cornerRadius: cornerRadius).fill(fill)
                    RoundedRectangle(cornerRadius: cornerRadius)
                        .fill(Color.primary.opacity(configuration.isPressed ? 0.09 : isOver && isEnabled ? 0.05 : 0))
                }
                .opacity(isEnabled ? 1 : 0.5)
        }
    }
}

// MARK: - Small things

/// A moment of a meeting, "12:40".
struct TimeChip: View {
    let time: String

    var body: some View {
        Text(time)
            .font(.system(size: 12, weight: .medium).monospacedDigit())
            .foregroundStyle(Theme.accent)
            .padding(.horizontal, 7)
            .padding(.vertical, 2)
            .background(Theme.selection, in: Capsule())
    }
}

/// "12:40" for "00:12:40": meetings under an hour don't need the zeros.
func shortTime(_ time: String) -> String {
    time.hasPrefix("00:") && time.count == 8 ? String(time.dropFirst(3)) : time
}

/// A voice of the transcript: its number until it has a name, then the initial.
struct Avatar: View {
    let label: String
    var name: String?
    var size: CGFloat = 24

    var body: some View {
        Text(initial)
            .font(.system(size: size * 0.44, weight: .semibold))
            .foregroundStyle(Theme.onFill)
            .frame(width: size, height: size)
            .background(Theme.color(forSpeaker: label), in: Circle())
            .accessibilityHidden(true)
    }

    private var initial: String {
        if let name, let first = name.first { return String(first).uppercased() }
        return Theme.speakerNumber(label).map(String.init) ?? String(label.prefix(1))
    }
}

/// How much of a job is done, or a spinner when nobody knows.
struct ProgressRing: View {
    let fraction: Double?
    var size: CGFloat = 16

    var body: some View {
        if let fraction {
            ZStack {
                Circle().stroke(Theme.fillStrong, lineWidth: size * 0.14)
                Circle().trim(from: 0, to: max(0.03, fraction))
                    .stroke(Theme.accent, style: StrokeStyle(lineWidth: size * 0.14, lineCap: .round))
                    .rotationEffect(.degrees(-90))
            }
            .padding(size * 0.07)
            .frame(width: size, height: size)
            .motion(Motion.swap, value: fraction)
            .accessibilityElement()
            .accessibilityLabel("\(Int(fraction * 100)) percent")
        } else {
            ProgressView()
                .controlSize(size > 24 ? .regular : .small)
                .frame(width: size, height: size)
        }
    }
}

/// An icon, a title, a sentence and the action that fills the gap.
struct EmptyState<Actions: View>: View {
    let symbol: String
    let title: String
    let message: String
    @ViewBuilder var actions: () -> Actions

    var body: some View {
        VStack(spacing: 8) {
            Image(systemName: symbol)
                .font(.system(size: 30, weight: .light))
                .foregroundStyle(Theme.accent)
                .padding(.bottom, 6)
                .accessibilityHidden(true)
            Text(title).font(.sectionTitle)
            Text(message)
                .font(.reading)
                .foregroundStyle(.secondary)
                .multilineTextAlignment(.center)
                .lineSpacing(3)
                .frame(maxWidth: 400)
                .fixedSize(horizontal: false, vertical: true)
            actions().padding(.top, 10)
        }
        .frame(maxWidth: .infinity, minHeight: 300)
    }
}

extension EmptyState where Actions == EmptyView {
    init(symbol: String, title: String, message: String) {
        self.init(symbol: symbol, title: title, message: message) { EmptyView() }
    }
}

extension View {
    /// Something the user should look at, on the page.
    func notice() -> some View {
        padding(14)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(Theme.fill, in: RoundedRectangle(cornerRadius: 14))
    }

    /// Keeps the text that scrolls under the toolbar from mixing with what is on it. Before
    /// macOS 26 the toolbar does it by itself.
    @ViewBuilder
    func clearToolbarEdge() -> some View {
        #if compiler(>=6.2)
        if #available(macOS 26, *) {
            scrollEdgeEffectStyle(.hard, for: .top)
        } else {
            self
        }
        #else
        self
        #endif
    }

    /// The material of what floats over the page. Liquid Glass where macOS has it.
    @ViewBuilder
    func glass(cornerRadius: CGFloat, shadow: Bool = true) -> some View {
        let shape = RoundedRectangle(cornerRadius: cornerRadius, style: .continuous)
        #if compiler(>=6.2)  // the first Command Line Tools with the macOS 26 SDK
        if #available(macOS 26, *) {
            glassEffect(.regular, in: shape)
        } else {
            frosted(shape, shadow: shadow)
        }
        #else
        frosted(shape, shadow: shadow)
        #endif
    }

    private func frosted(_ shape: RoundedRectangle, shadow: Bool) -> some View {
        background(.regularMaterial, in: shape)
            .overlay(shape.strokeBorder(Color.primary.opacity(0.1), lineWidth: 0.5))
            .shadow(color: .black.opacity(shadow ? 0.18 : 0), radius: 18, y: 8)
    }
}
