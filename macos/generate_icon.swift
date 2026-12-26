import AppKit
import CoreGraphics
import Foundation

guard CommandLine.arguments.count >= 2 else {
    fputs("Usage: generate_icon <out_iconset_dir>\n", stderr)
    exit(1)
}
let outDir = URL(fileURLWithPath: CommandLine.arguments[1], isDirectory: true)
try FileManager.default.createDirectory(at: outDir, withIntermediateDirectories: true)

func renderIcon(size px: Int, to url: URL) {
    let cs = CGColorSpaceCreateDeviceRGB()
    let info = CGImageAlphaInfo.premultipliedLast.rawValue | CGBitmapInfo.byteOrder32Big.rawValue
    guard let ctx = CGContext(data: nil, width: px, height: px, bitsPerComponent: 8, bytesPerRow: px * 4, space: cs, bitmapInfo: info) else { return }
    let s = CGFloat(px)
    let pad = s * 0.08
    let rect = CGRect(x: pad, y: pad, width: s - pad * 2, height: s - pad * 2)
    let radius = rect.width * 0.22
    let clipPath = CGPath(roundedRect: rect, cornerWidth: radius, cornerHeight: radius, transform: nil)

    ctx.saveGState()
    ctx.addPath(clipPath)
    ctx.clip()
    let colors = [
        CGColor(colorSpace: cs, components: [1.0, 0.467, 0.533, 1.0])!, // #FF7788
        CGColor(colorSpace: cs, components: [0.733, 0.490, 0.639, 1.0])!, // #BB7DA3
        CGColor(colorSpace: cs, components: [0.039, 0.667, 0.941, 1.0])!, // #0AAAF0
    ] as CFArray
    if let grad = CGGradient(colorsSpace: cs, colors: colors, locations: [0.0, 0.48, 1.0]) {
        ctx.drawLinearGradient(grad, start: CGPoint(x: rect.minX, y: rect.maxY), end: CGPoint(x: rect.maxX, y: rect.minY), options: [])
    }
    ctx.restoreGState()

    // Draw crisp white waveform bars centered
    let heights: [CGFloat] = [0.22, 0.42, 0.60, 0.36, 0.52, 0.26]
    let barW = rect.width * 0.075
    let gap = rect.width * 0.055
    let totalW = CGFloat(heights.count) * barW + CGFloat(heights.count - 1) * gap
    let startX = rect.midX - totalW / 2.0
    ctx.setFillColor(CGColor(colorSpace: cs, components: [1, 1, 1, 0.96])!)
    for (i, hRatio) in heights.enumerated() {
        let bh = rect.height * hRatio
        let bx = startX + CGFloat(i) * (barW + gap)
        let by = rect.midY - bh / 2.0
        let barRect = CGRect(x: bx, y: by, width: barW, height: bh)
        ctx.addPath(CGPath(roundedRect: barRect, cornerWidth: barW / 2, cornerHeight: barW / 2, transform: nil))
        ctx.fillPath()
    }

    if let img = ctx.makeImage() {
        let rep = NSBitmapImageRep(cgImage: img)
        if let png = rep.representation(using: .png, properties: [:]) {
            try? png.write(to: url)
        }
    }
}

let specs: [(String, Int)] = [
    ("icon_16x16.png", 16), ("icon_16x16@2x.png", 32),
    ("icon_32x32.png", 32), ("icon_32x32@2x.png", 64),
    ("icon_128x128.png", 128), ("icon_128x128@2x.png", 256),
    ("icon_256x256.png", 256), ("icon_256x256@2x.png", 512),
    ("icon_512x512.png", 512), ("icon_512x512@2x.png", 1024),
]
for (name, size) in specs {
    renderIcon(size: size, to: outDir.appendingPathComponent(name))
}
