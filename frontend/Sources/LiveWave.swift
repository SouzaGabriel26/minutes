import SwiftUI

/// The last few seconds of both channels: you above the line, the computer's audio below it.
/// A silent mic or missing system audio is a missing half.
struct LiveWave: View {
    @EnvironmentObject private var session: MeetingSession
    @EnvironmentObject private var health: SystemHealth
    @StateObject private var trail = LevelTrail()

    var body: some View {
        // Under thermal throttling, redraw less.
        TimelineView(.periodic(from: .now, by: health.isThermallyThrottled ? 0.5 : 0.1)) { context in
            let levels = trail.add(you: session.mic.stats.snapshot.level, them: session.system.stats.snapshot.level,
                                   at: context.date)
            Canvas { canvas, size in
                let width: CGFloat = 2.5, step: CGFloat = 4.5
                let shown = levels.suffix(Int((size.width + step - width) / step))
                let half = size.height / 2
                for (i, level) in shown.reversed().enumerated() {
                    // The newest on the right.
                    let x = size.width - width - CGFloat(i) * step
                    let you = max(1.5, (half - 1) * level.you), them = max(1.5, (half - 1) * level.them)
                    // The oldest fade out.
                    canvas.opacity = min(1, Double(x / 24) + 0.15)
                    canvas.fill(Path(roundedRect: CGRect(x: x, y: half - 0.5 - you, width: width, height: you),
                                     cornerRadius: width / 2), with: .color(Theme.accent))
                    canvas.fill(Path(roundedRect: CGRect(x: x, y: half + 0.5, width: width, height: them),
                                     cornerRadius: width / 2), with: .color(Theme.them))
                }
            }
        }
        .accessibilityElement()
        .accessibilityLabel("Live levels: your microphone and the computer's audio")
    }
}

/// Kept between redraws. Publishes nothing: the timeline already redraws the wave.
private final class LevelTrail: ObservableObject {
    struct Levels {
        let you: CGFloat
        let them: CGFloat
    }

    private var levels: [Levels] = []
    private var last = Date.distantPast

    func add(you: Float, them: Float, at date: Date) -> [Levels] {
        // The same moment can be drawn twice.
        if date > last {
            last = date
            levels.append(Levels(you: Self.height(you), them: Self.height(them)))
            if levels.count > 80 { levels.removeFirst() }
        }
        return levels
    }

    /// -55 dB … -10 dB mapped to 0 … 1: speech fills it, and room noise doesn't.
    private static func height(_ rms: Float) -> CGFloat {
        CGFloat(min(max((20 * log10(max(rms, 1e-6)) + 55) / 45, 0), 1))
    }
}

/// How long the meeting has been recording.
struct RecordingClock: View {
    let since: Date

    var body: some View {
        TimelineView(.periodic(from: since, by: 1)) { context in
            Text(shortTime(formatElapsed(max(0, context.date.timeIntervalSince(since)))))
                .monospacedDigit()
        }
        .fixedSize()
        .accessibilityLabel("Recording time")
    }
}
