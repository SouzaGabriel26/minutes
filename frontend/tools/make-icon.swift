// Draws the app icon and writes Resources/AppIcon.icns.
// Without Xcode there is no asset catalog, so the icon is drawn in code and
// packed with iconutil. Run from frontend/ after changing the design:
//
//   swift tools/make-icon.swift && git add Resources/AppIcon.icns
import AppKit

// Big Sur / Tahoe icon grid on a 1024 canvas: an 824 pt rounded square with
// room around it for the shadow. macOS wraps icons that don't fill this shape
// in a grey tile, so the artwork keeps to it.
let canvas: CGFloat = 1024
let tile = CGRect(x: 100, y: 100, width: 824, height: 824)
let cornerRadius: CGFloat = 185
func color(_ hex: UInt32) -> CGColor {
    NSColor(srgbRed: CGFloat(hex >> 16 & 0xFF) / 255, green: CGFloat(hex >> 8 & 0xFF) / 255,
            blue: CGFloat(hex & 0xFF) / 255, alpha: 1).cgColor
}

/// One arch of the "m": up from the foot, over the shoulder and down. y grows upwards.
func arch(from left: CGFloat, in context: CGContext) {
    context.move(to: CGPoint(x: left, y: footY))
    context.addLine(to: CGPoint(x: left, y: shoulderY))
    context.addArc(center: CGPoint(x: left + archWidth / 2, y: shoulderY), radius: archWidth / 2,
                   startAngle: .pi, endAngle: 0, clockwise: true)
    context.addLine(to: CGPoint(x: left + archWidth, y: footY))
}

// The mark: two arches that share a leg, one per side of the conversation (blue for you,
// orange for them, as in the app). BrandMark.swift draws the same one for the menu bar.
let archWidth: CGFloat = 200
let stroke: CGFloat = 120
let shoulderY: CGFloat = 567
let footY: CGFloat = 357

func drawIcon(in context: CGContext) {
    let path = CGPath(roundedRect: tile, cornerWidth: cornerRadius, cornerHeight: cornerRadius, transform: nil)

    context.saveGState()
    context.setShadow(offset: CGSize(width: 0, height: -12), blur: 28,
                      color: NSColor.black.withAlphaComponent(0.3).cgColor)
    context.addPath(path)
    context.setFillColor(color(0xF4F7FB))
    context.fillPath()
    context.restoreGState()

    context.saveGState()
    context.addPath(path)
    context.clip()
    let gradient = CGGradient(colorsSpace: CGColorSpace(name: CGColorSpace.sRGB),
                              colors: [color(0xFFFFFF), color(0xE6EDF6)] as CFArray, locations: [0, 1])!
    context.drawLinearGradient(gradient, start: CGPoint(x: tile.midX, y: tile.maxY),
                               end: CGPoint(x: tile.midX, y: tile.minY), options: [])

    context.setLineWidth(stroke)
    context.setLineCap(.round)
    let left = tile.midX - archWidth
    arch(from: left, in: context)
    context.setStrokeColor(color(0x1769E0))
    context.strokePath()
    arch(from: left + archWidth, in: context)
    context.setStrokeColor(color(0xFF7A1F))
    context.strokePath()
    // The leg both share.
    context.move(to: CGPoint(x: tile.midX, y: footY))
    context.addLine(to: CGPoint(x: tile.midX, y: shoulderY))
    context.setStrokeColor(color(0x5A2F63))
    context.strokePath()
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
