// Draws the app icon and writes Resources/AppIcon.icns.
// Without Xcode there is no asset catalog, so the icon is drawn in code and
// packed with iconutil. Run from the repo root after changing the design:
//
//   swift tools/make-icon.swift && git add Resources/AppIcon.icns
import AppKit

// Big Sur / Tahoe icon grid on a 1024 canvas: an 824 pt rounded square with
// room around it for the shadow. macOS wraps icons that don't fill this shape
// in a grey tile, so the artwork keeps to it.
let canvas: CGFloat = 1024
let tile = CGRect(x: 100, y: 100, width: 824, height: 824)
let cornerRadius: CGFloat = 185
let top = NSColor(srgbRed: 0.27, green: 0.52, blue: 0.98, alpha: 1)     // blue
let bottom = NSColor(srgbRed: 0.53, green: 0.33, blue: 0.93, alpha: 1)  // violet
// Bar heights of the waveform, as fractions of the tile.
let bars: [CGFloat] = [0.16, 0.30, 0.52, 0.38, 0.62, 0.44, 0.26, 0.14]

func drawIcon(in context: CGContext) {
    let path = CGPath(roundedRect: tile, cornerWidth: cornerRadius, cornerHeight: cornerRadius, transform: nil)

    context.saveGState()
    context.setShadow(offset: CGSize(width: 0, height: -12), blur: 28,
                      color: NSColor.black.withAlphaComponent(0.3).cgColor)
    context.addPath(path)
    context.setFillColor(bottom.cgColor)
    context.fillPath()
    context.restoreGState()

    context.saveGState()
    context.addPath(path)
    context.clip()
    let gradient = CGGradient(colorsSpace: CGColorSpace(name: CGColorSpace.sRGB),
                              colors: [top.cgColor, bottom.cgColor] as CFArray, locations: [0, 1])!
    context.drawLinearGradient(gradient, start: CGPoint(x: tile.minX, y: tile.maxY),
                               end: CGPoint(x: tile.maxX, y: tile.minY), options: [])

    let barWidth: CGFloat = 52
    let gap: CGFloat = 30
    let total = CGFloat(bars.count) * barWidth + CGFloat(bars.count - 1) * gap
    var x = tile.midX - total / 2
    context.setFillColor(NSColor.white.cgColor)
    for fraction in bars {
        let height = tile.height * fraction
        let bar = CGRect(x: x, y: tile.midY - height / 2, width: barWidth, height: height)
        context.addPath(CGPath(roundedRect: bar, cornerWidth: barWidth / 2, cornerHeight: barWidth / 2, transform: nil))
        x += barWidth + gap
    }
    context.fillPath()
    context.restoreGState()
}

func png(size: Int) -> Data {
    let rep = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: size, pixelsHigh: size,
                               bitsPerSample: 8, samplesPerPixel: 4, hasAlpha: true, isPlanar: false,
                               colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0)!
    let context = NSGraphicsContext(bitmapImageRep: rep)!.cgContext
    let scale = CGFloat(size) / canvas
    context.scaleBy(x: scale, y: scale)
    drawIcon(in: context)
    return rep.representation(using: .png, properties: [:])!
}

let fm = FileManager.default
let iconset = URL(fileURLWithPath: NSTemporaryDirectory()).appendingPathComponent("AppIcon.iconset")
try? fm.removeItem(at: iconset)
try fm.createDirectory(at: iconset, withIntermediateDirectories: true)
for points in [16, 32, 128, 256, 512] {
    try png(size: points).write(to: iconset.appendingPathComponent("icon_\(points)x\(points).png"))
    try png(size: points * 2).write(to: iconset.appendingPathComponent("icon_\(points)x\(points)@2x.png"))
}
try fm.createDirectory(atPath: "Resources", withIntermediateDirectories: true)
let iconutil = Process()
iconutil.executableURL = URL(fileURLWithPath: "/usr/bin/iconutil")
iconutil.arguments = ["-c", "icns", iconset.path, "-o", "Resources/AppIcon.icns"]
try iconutil.run()
iconutil.waitUntilExit()
try? fm.removeItem(at: iconset)
guard iconutil.terminationStatus == 0 else { exit(1) }
print("Wrote Resources/AppIcon.icns")
