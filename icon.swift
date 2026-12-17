import AppKit

let output = URL(fileURLWithPath: "Zeus.iconset", isDirectory: true)
try FileManager.default.createDirectory(at: output, withIntermediateDirectories: true)
func color(_ r: CGFloat, _ g: CGFloat, _ b: CGFloat, _ a: CGFloat = 1) -> NSColor {
    .init(srgbRed: r / 255, green: g / 255, blue: b / 255, alpha: a)
}
for side in [16, 32, 128, 256, 512] {
    for scale in [1, 2] {
        let pixels = side * scale
        let rep = NSBitmapImageRep(
            bitmapDataPlanes: nil, pixelsWide: pixels, pixelsHigh: pixels, bitsPerSample: 8,
            samplesPerPixel: 4, hasAlpha: true, isPlanar: false, colorSpaceName: .deviceRGB, bytesPerRow: 0,
            bitsPerPixel: 0)!
        let ctx = NSGraphicsContext(bitmapImageRep: rep)!
        NSGraphicsContext.saveGraphicsState()
        NSGraphicsContext.current = ctx
        let s = CGFloat(pixels) / 1024
        ctx.cgContext.scaleBy(x: s, y: s)
        let box = NSBezierPath(
            roundedRect: NSRect(x: 96, y: 96, width: 832, height: 832), xRadius: 201, yRadius: 201)
        NSGraphicsContext.saveGraphicsState()
        let sh = NSShadow()
        sh.shadowColor = color(7, 9, 37, 0.28)
        sh.shadowOffset = NSSize(width: 0, height: -17)
        sh.shadowBlurRadius = 30
        sh.set()
        color(26, 37, 80).setFill()
        box.fill()
        NSGraphicsContext.restoreGraphicsState()
        NSGradient(colors: [color(102, 119, 255), color(68, 62, 213), color(39, 28, 134)])!.draw(
            in: box, angle: -65)
        box.lineWidth = 8
        color(246, 248, 255, 0.24).setStroke()
        box.stroke()
        let bolt = NSBezierPath()
        let points: [(CGFloat, CGFloat)] = [
            (617, 824), (304, 490), (528, 490), (403, 199), (739, 555), (512, 555),
        ]
        for (i, x) in points.enumerated() {
            let p = NSPoint(x: x.0, y: x.1)
            if i == 0 { bolt.move(to: p) } else { bolt.line(to: p) }
        }
        bolt.close()
        bolt.lineWidth = 44
        bolt.lineJoinStyle = .round
        color(249, 252, 255).set()
        bolt.stroke()
        bolt.fill()
        let bar = NSBezierPath(
            roundedRect: .init(x: 615, y: 220, width: 168, height: 56), xRadius: 28, yRadius: 28)
        color(120, 233, 255).setFill()
        bar.fill()
        NSGraphicsContext.restoreGraphicsState()
        let name = "icon_\(side)x\(side)" + (scale == 2 ? "@2x" : "") + ".png"
        try rep.representation(using: .png, properties: [:])!.write(to: output.appendingPathComponent(name))
    }
}
