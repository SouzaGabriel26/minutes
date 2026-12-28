import AppKit

/// The mark: an "m" made of two arches, one per side of the conversation. The app icon
/// (tools/make-icon.swift) draws the same one in color.
enum BrandMark {
    /// For the menu bar. Idle, a template, which takes the menu bar's own color; recording,
    /// white on a red tile, so that not only the color tells them apart.
    static func image(recording: Bool) -> NSImage {
        let image = NSImage(size: NSSize(width: recording ? 24 : 18, height: 16), flipped: false) { bounds in
            if recording {
                NSColor.systemRed.setFill()
                NSBezierPath(roundedRect: bounds, xRadius: 5, yRadius: 5).fill()
                // The mark in the middle, with room around it.
                let transform = NSAffineTransform()
                transform.translateX(by: 5, yBy: 1.8)
                transform.scale(by: 0.78)
                transform.concat()
            }
            let path = NSBezierPath()
            let left: CGFloat = 2.6, step: CGFloat = 6.4, foot: CGFloat = 3, shoulder: CGFloat = 9.6
            for arch in 0..<2 {
                let x = left + CGFloat(arch) * step
                path.move(to: NSPoint(x: x, y: foot))
                path.line(to: NSPoint(x: x, y: shoulder))
                path.appendArc(withCenter: NSPoint(x: x + step / 2, y: shoulder), radius: step / 2,
                               startAngle: 180, endAngle: 0, clockwise: true)
                path.line(to: NSPoint(x: x + step, y: foot))
            }
            path.lineWidth = 2.7
            path.lineCapStyle = .round
            path.lineJoinStyle = .round
            (recording ? NSColor.white : .black).setStroke()
            path.stroke()
            return true
        }
        image.isTemplate = !recording
        image.accessibilityDescription = recording ? "Recording" : "Minutes"
        return image
    }
}
