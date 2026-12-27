import AppKit
import CoreGraphics
import CoreText
import Darwin
import Foundation

// MARK: - Models

struct SubtitleLinePayload: Codable {
    var text: String
    var newest: Bool?
    var heartbeat: Int?
}

struct AppearancePayload: Codable {
    var caption_background: String?
    var caption_align: String?
    var caption_opacity: Int?
    var caption_spacing: Int?
    var caption_width: Int?
    var caption_corners: String?
    var caption_presentation: String?
    var caption_ink: String?
    var history_ink: String?
    var history_transparency: Int?
    var outline_color: String?
    var outline_percent: Int?
    var overlay_font_size: Int?
    var overlay_hold_seconds: Int?
    var overlay_show_source: Bool?
    var overlay_color: String?
    var overlay_style: String?
    var overlay_font: String?
    var overlay_geometry: String?
}

struct FramePayload: Codable {
    var lines: [SubtitleLinePayload]?
    var source: String?
    var appearance: AppearancePayload?
    var color: String?
    var style: String?
    var font: String?
    var font_size: Int?
    var quit: Bool?
}

struct GeometryRecord: Codable {
    var width: Int
    var height: Int
    var x: Int
    var y: Int
}

struct OverlayRenderState {
    var lines: [SubtitleLinePayload] = []
    var sourceLines: [String] = []
    var fontFamily: String = "PingFang SC"
    var fontSize: CGFloat = 32
    var colorHex: String = "#FFFFFF"
    var style: String = "solid" // "solid" | "gradient"
    var captionBackground: String = "#1A1A1E"
    var captionAlign: String = "center"
    var captionOpacity: Int = 0
    var captionSpacing: CGFloat = 0
    var captionWidth: CGFloat = 100
    var captionCorners: String = "round"
    var captionPresentation: String = "card"
    var captionInk: String = ""
    var historyInk: String = ""
    var historyTransparency: Int = 0
    var outlineColor: String = ""
    var outlinePercent: CGFloat = 100
    var showSource: Bool = false
}

// MARK: - Color & Font utilities (matching overlay_style.py)

private let darkRimHex = "#08080C"
private let historyDim: CGFloat = 0.62
private let lightHistoryDim: CGFloat = 0.82
private let araleHistoryHex = "#B8AA2E"
private let gradientStops: [(CGFloat, String)] = [
    (0.00, "#FF7788"),
    (0.30, "#FF7788"),
    (0.50, "#BB7DA3"),
    (1.00, "#0AAAF0"),
]

private func parseHexRGB(_ hex: String) -> (CGFloat, CGFloat, CGFloat)? {
    let trimmed = hex.trimmingCharacters(in: .whitespacesAndNewlines)
    guard trimmed.hasPrefix("#") else { return nil }
    let digits = String(trimmed.dropFirst())
    let expanded: String
    if digits.count == 3 {
        expanded = digits.map { "\($0)\($0)" }.joined()
    } else if digits.count == 6 {
        expanded = digits
    } else {
        return nil
    }
    guard let value = UInt32(expanded, radix: 16) else { return nil }
    let r = CGFloat((value >> 16) & 0xFF) / 255.0
    let g = CGFloat((value >> 8) & 0xFF) / 255.0
    let b = CGFloat(value & 0xFF) / 255.0
    return (r, g, b)
}

private func cgColor(_ hex: String, alpha: CGFloat = 1.0, dim: CGFloat = 1.0) -> CGColor {
    let (r, g, b) = parseHexRGB(hex) ?? (1.0, 1.0, 1.0)
    return CGColor(
        colorSpace: CGColorSpaceCreateDeviceRGB(),
        components: [r * dim, g * dim, b * dim, max(0, min(1, alpha))]
    )!
}

private func colorStyle(_ hex: String) -> String {
    let norm = hex.trimmingCharacters(in: .whitespacesAndNewlines).uppercased()
    if norm == "#FFFFFF" { return "default" }
    if norm == "#FFEE55" || norm == "#FFBBCC" { return "light" }
    return "normal"
}

private func outlineWidths(fontSize: CGFloat) -> (CGFloat, CGFloat) {
    let size = max(1.0, fontSize)
    return (max(1.0, size * 0.0526), max(0.5, size * 0.0263))
}

private func resolveMacFontFamily(_ raw: String) -> String {
    let lower = raw.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
    if lower.isEmpty || lower.contains("yahei") || lower.contains("微软雅黑") || lower.contains("pingfang") || lower.contains("苹方") {
        return "PingFang SC"
    }
    if lower.contains("simhei") || lower.contains("黑体") || lower.contains("heiti") {
        return "Heiti SC"
    }
    if lower.contains("hiragino") || lower.contains("冬青") {
        return "Hiragino Sans GB"
    }
    if lower.contains("song") || lower.contains("宋体") {
        return "Songti SC"
    }
    return raw
}

private func makeCTFont(family: String, size: CGFloat, bold: Bool) -> CTFont {
    let resolved = resolveMacFontFamily(family)
    let weight: NSFont.Weight = bold ? .bold : .medium
    if resolved == "PingFang SC" {
        let name = bold ? "PingFangSC-Semibold" : "PingFangSC-Regular"
        if let f = NSFont(name: name, size: size) {
            return f as CTFont
        }
    } else if resolved == "Heiti SC" {
        let name = bold ? "STHeitiSC-Medium" : "STHeitiSC-Light"
        if let f = NSFont(name: name, size: size) {
            return f as CTFont
        }
    } else if resolved == "Hiragino Sans GB" {
        let name = bold ? "HiraginoSansGB-W6" : "HiraginoSansGB-W3"
        if let f = NSFont(name: name, size: size) {
            return f as CTFont
        }
    }
    let desc = NSFontDescriptor(fontAttributes: [
        .family: resolved,
        .traits: [NSFontDescriptor.TraitKey.weight: weight],
    ])
    if let f = NSFont(descriptor: desc, size: size) {
        return f as CTFont
    }
    return NSFont.systemFont(ofSize: size, weight: weight) as CTFont
}

// MARK: - CoreGraphics + CoreText Subtitle Renderer

private final class SubtitleRenderer {
    private static func makeAttributedString(
        _ text: String,
        font: CTFont,
        tracking: CGFloat
    ) -> NSAttributedString {
        var attrs: [NSAttributedString.Key: Any] = [
            NSAttributedString.Key(kCTFontAttributeName as String): font,
        ]
        if abs(tracking) > 0.01 {
            attrs[.kern] = tracking
        }
        return NSAttributedString(string: text, attributes: attrs)
    }

    private static func glyphPath(for line: CTLine, origin: CGPoint, widthScale: CGFloat) -> CGPath {
        let path = CGMutablePath()
        let runs = CTLineGetGlyphRuns(line) as? [CTRun] ?? []
        for run in runs {
            let count = CTRunGetGlyphCount(run)
            guard count > 0 else { continue }
            let attrs = CTRunGetAttributes(run) as NSDictionary
            guard let runFontObj = attrs[kCTFontAttributeName as String] else { continue }
            let runFont = runFontObj as! CTFont
            var glyphs = [CGGlyph](repeating: 0, count: count)
            var positions = [CGPoint](repeating: .zero, count: count)
            CTRunGetGlyphs(run, CFRangeMake(0, count), &glyphs)
            CTRunGetPositions(run, CFRangeMake(0, count), &positions)
            for i in 0..<count {
                guard let gPath = CTFontCreatePathForGlyph(runFont, glyphs[i], nil) else { continue }
                let transform = CGAffineTransform(
                    a: widthScale, b: 0,
                    c: 0, d: 1.0,
                    tx: origin.x + positions[i].x * widthScale,
                    ty: origin.y + positions[i].y
                )
                path.addPath(gPath, transform: transform)
            }
        }
        return path
    }

    private static func lineWidth(_ line: CTLine, widthScale: CGFloat) -> CGFloat {
        var ascent: CGFloat = 0
        var descent: CGFloat = 0
        var leading: CGFloat = 0
        let w = CGFloat(CTLineGetTypographicBounds(line, &ascent, &descent, &leading))
        return w * widthScale
    }

    private static func alignedOriginX(
        lineWidth: CGFloat,
        margin: CGFloat,
        canvasWidth: CGFloat,
        align: String
    ) -> CGFloat {
        let usable = max(1, canvasWidth - margin * 2)
        switch align {
        case "left":
            return margin
        case "right":
            return max(margin, canvasWidth - margin - lineWidth)
        default:
            return margin + max(0, (usable - lineWidth) / 2.0)
        }
    }

    static func draw(in ctx: CGContext, size: CGSize, state: OverlayRenderState) {
        ctx.clear(CGRect(origin: .zero, size: size))
        let visibleLines = state.lines.filter { !$0.text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty }
        let sourceLines = state.showSource
            ? state.sourceLines.filter { !$0.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty }
            : []
        if visibleLines.isEmpty && sourceLines.isEmpty {
            return
        }

        ctx.setAllowsAntialiasing(true)
        ctx.setShouldAntialias(true)
        ctx.setAllowsFontSmoothing(true)
        ctx.setShouldSmoothFonts(true)

        let margin: CGFloat = 20.0
        let widthScale = max(0.5, min(1.8, state.captionWidth / 100.0))
        let tracking = state.captionSpacing
        let align = state.captionAlign
        let fontSize = max(15.0, min(256.0, state.fontSize))
        let sourceFontSize = max(13.0, fontSize * 0.65)
        let lineHeight = fontSize * 1.38
        let sourceLineHeight = sourceFontSize * 1.34
        let blockGap: CGFloat = sourceLines.isEmpty ? 0 : 12.0

        let boldFont = makeCTFont(family: state.fontFamily, size: fontSize, bold: true)
        let regularFont = makeCTFont(family: state.fontFamily, size: fontSize, bold: false)
        let sourceFont = makeCTFont(family: state.fontFamily, size: sourceFontSize, bold: false)

        let totalTransHeight = CGFloat(visibleLines.count) * lineHeight
        let totalSourceHeight = CGFloat(sourceLines.count) * sourceLineHeight
        let totalHeight = totalTransHeight + totalSourceHeight + blockGap

        // Note: CoreGraphics coordinate system has y=0 at bottom.
        // Anchor the subtitle block to the bottom margin (`margin`).
        let blockBottomY = margin
        let blockTopY = min(size.height - margin, blockBottomY + totalHeight)

        // Pre-layout lines to compute exact backdrop bounds.
        struct LaidOutLine {
            let ctLine: CTLine
            let width: CGFloat
            let originX: CGFloat
            let baselineY: CGFloat
            let rect: CGRect
            let isSource: Bool
            let newest: Bool
            let heartbeat: Int
        }

        var laidOut: [LaidOutLine] = []

        // Translation lines (index 0 at top of translation block, last at bottom).
        for (idx, item) in visibleLines.enumerated() {
            let isNewest = item.newest ?? (idx == visibleLines.count - 1)
            let font = isNewest ? boldFont : regularFont
            let attr = makeAttributedString(item.text, font: font, tracking: tracking)
            let ctLine = CTLineCreateWithAttributedString(attr)
            let w = lineWidth(ctLine, widthScale: widthScale)
            let x = alignedOriginX(lineWidth: w, margin: margin, canvasWidth: size.width, align: align)
            // Bottom-most line is idx == visibleLines.count - 1.
            let revIdx = CGFloat(visibleLines.count - 1 - idx)
            let rowBottom = blockBottomY + revIdx * lineHeight
            let baselineY = rowBottom + lineHeight * 0.24
            let hbCount = min(30, max(0, item.heartbeat ?? 0))
            let hbExtra: CGFloat = hbCount > 0 ? CGFloat(hbCount) * (fontSize * 0.36) + 14.0 : 0.0
            let rect = CGRect(x: x - 14, y: rowBottom, width: w + 28 + hbExtra, height: lineHeight)
            laidOut.append(LaidOutLine(
                ctLine: ctLine,
                width: w,
                originX: x,
                baselineY: baselineY,
                rect: rect,
                isSource: false,
                newest: isNewest,
                heartbeat: hbCount
            ))
        }

        // Source lines placed directly above translation lines.
        for (idx, text) in sourceLines.enumerated() {
            let attr = makeAttributedString(text, font: sourceFont, tracking: 0)
            let ctLine = CTLineCreateWithAttributedString(attr)
            let w = lineWidth(ctLine, widthScale: 1.0)
            let x = alignedOriginX(lineWidth: w, margin: margin, canvasWidth: size.width, align: align)
            let revIdx = CGFloat(sourceLines.count - 1 - idx)
            let rowBottom = blockBottomY + totalTransHeight + blockGap + revIdx * sourceLineHeight
            let baselineY = rowBottom + sourceLineHeight * 0.24
            let rect = CGRect(x: x - 10, y: rowBottom + 1, width: w + 20, height: sourceLineHeight - 2)
            laidOut.append(LaidOutLine(
                ctLine: ctLine,
                width: w,
                originX: x,
                baselineY: baselineY,
                rect: rect,
                isSource: true,
                newest: false,
                heartbeat: 0
            ))
        }

        // 1. Optional backdrop card or per-line plates
        if state.captionOpacity > 0 {
            let bgAlpha = CGFloat(max(0, min(100, state.captionOpacity))) / 100.0
            let bgColor = cgColor(state.captionBackground, alpha: bgAlpha)
            let radius: CGFloat = state.captionCorners == "square" ? 0.0 : 12.0
            ctx.saveGState()
            ctx.setFillColor(bgColor)
            if state.captionPresentation == "lines" {
                for row in laidOut {
                    let clamped = row.rect.intersection(CGRect(x: 6, y: 6, width: size.width - 12, height: size.height - 12))
                    if !clamped.isNull && !clamped.isEmpty {
                        let r = min(radius, min(clamped.width, clamped.height) / 2.0)
                        let p = CGPath(roundedRect: clamped, cornerWidth: r, cornerHeight: r, transform: nil)
                        ctx.addPath(p)
                        ctx.fillPath()
                    }
                }
            } else {
                var unionRect = CGRect.null
                for row in laidOut {
                    unionRect = unionRect.union(row.rect)
                }
                if !unionRect.isNull {
                    let padded = unionRect.insetBy(dx: -8, dy: -6)
                        .intersection(CGRect(x: 6, y: 6, width: size.width - 12, height: size.height - 12))
                    let r = min(radius, min(padded.width, padded.height) / 2.0)
                    let p = CGPath(roundedRect: padded, cornerWidth: r, cornerHeight: r, transform: nil)
                    ctx.addPath(p)
                    ctx.fillPath()
                }
            }
            ctx.restoreGState()
        }

        // 2. Render text paths (drop shadow -> dark rim -> optional member outline -> fill / gradient)
        let (themeW, rimW) = outlineWidths(fontSize: fontSize)
        let outlineFactor = max(0.0, min(2.5, state.outlinePercent / 100.0))
        let mode = colorStyle(state.colorHex)
        let customOutline = parseHexRGB(state.outlineColor) != nil ? state.outlineColor : nil
        let customInk = parseHexRGB(state.captionInk) != nil ? state.captionInk : nil
        let customHistoryInk = parseHexRGB(state.historyInk) != nil ? state.historyInk : nil
        let historyAlpha = max(0.0, min(1.0, 1.0 - CGFloat(max(0, min(100, state.historyTransparency))) / 100.0))

        for row in laidOut {
            let scale = row.isSource ? 1.0 : widthScale
            let path = glyphPath(for: row.ctLine, origin: CGPoint(x: row.originX, y: row.baselineY), widthScale: scale)
            if path.isEmpty { continue }

            if row.isSource {
                ctx.saveGState()
                ctx.setLineJoin(.round)
                ctx.setLineCap(.round)
                if outlineFactor > 0 {
                    ctx.addPath(path)
                    ctx.setStrokeColor(cgColor(darkRimHex, alpha: 0.95))
                    ctx.setLineWidth(4.0 * outlineFactor)
                    ctx.strokePath()
                }
                ctx.addPath(path)
                ctx.setFillColor(cgColor("#D0D0D0", alpha: 1.0))
                ctx.fillPath()
                ctx.restoreGState()
                continue
            }

            if !row.newest && historyAlpha <= 0.001 {
                continue
            }
            let useHistoryLayer = !row.newest && historyAlpha < 0.999
            if useHistoryLayer {
                ctx.saveGState()
                ctx.setAlpha(historyAlpha)
                ctx.beginTransparencyLayer(auxiliaryInfo: nil)
            }

            // Drop shadow (dx=+2, dy=-3 in CG bottom-up coordinates)
            ctx.saveGState()
            var shadowTx = CGAffineTransform(translationX: 2.0, y: -3.0)
            if let shadowPath = path.copy(using: &shadowTx) {
                ctx.addPath(shadowPath)
                ctx.setFillColor(cgColor("#000000", alpha: 0x55 / 255.0))
                ctx.fillPath()
            }
            ctx.restoreGState()

            // Outer dark rim + optional member outline
            if outlineFactor > 0 {
                ctx.saveGState()
                ctx.setLineJoin(.round)
                ctx.setLineCap(.round)
                let totalStroke = (themeW + rimW) * 2.0 * outlineFactor
                ctx.addPath(path)
                ctx.setStrokeColor(cgColor(customOutline ?? darkRimHex, alpha: 1.0))
                ctx.setLineWidth(totalStroke)
                ctx.strokePath()

                if customOutline == nil && state.style != "gradient" && mode == "normal" {
                    let memberStroke = themeW * 2.0 * outlineFactor
                    ctx.addPath(path)
                    ctx.setStrokeColor(cgColor(state.colorHex, alpha: 1.0, dim: 1.0))
                    ctx.setLineWidth(memberStroke)
                    ctx.strokePath()
                }
                ctx.restoreGState()
            }

            // Glyph fill (4-stop vertical band gradient or solid)
            ctx.saveGState()
            let useGradient = state.style == "gradient" && (row.newest ? (customInk == nil) : (customHistoryInk == nil))
            if useGradient {
                let bounds = path.boundingBoxOfPath
                let dim = row.newest ? 1.0 : historyDim
                let colors = gradientStops.map { cgColor($0.1, alpha: 1.0, dim: dim) } as CFArray
                let locations = gradientStops.map { $0.0 }
                if let gradient = CGGradient(
                    colorsSpace: CGColorSpaceCreateDeviceRGB(),
                    colors: colors,
                    locations: locations
                ) {
                    ctx.addPath(path)
                    ctx.clip()
                    // Top of letters = maxY (stop 0.00 pink), bottom = minY (stop 1.00 azure)
                    ctx.drawLinearGradient(
                        gradient,
                        start: CGPoint(x: bounds.midX, y: bounds.maxY),
                        end: CGPoint(x: bounds.midX, y: bounds.minY),
                        options: [.drawsBeforeStartLocation, .drawsAfterEndLocation]
                    )
                }
            } else {
                let fillCG: CGColor
                if row.newest {
                    let baseHex = customInk ?? (mode == "light" ? state.colorHex : "#FFFFFF")
                    fillCG = cgColor(baseHex, alpha: 1.0, dim: 1.0)
                } else if let histHex = customHistoryInk {
                    fillCG = cgColor(histHex, alpha: 1.0, dim: 1.0)
                } else if let inkHex = customInk {
                    fillCG = cgColor(inkHex, alpha: 1.0, dim: historyDim)
                } else if state.colorHex.uppercased() == "#FFEE55" {
                    fillCG = cgColor(araleHistoryHex, alpha: 1.0, dim: 1.0)
                } else if mode == "light" {
                    fillCG = cgColor(state.colorHex, alpha: 1.0, dim: lightHistoryDim)
                } else {
                    fillCG = cgColor("#FFFFFF", alpha: 1.0, dim: historyDim)
                }
                ctx.addPath(path)
                ctx.setFillColor(fillCG)
                ctx.fillPath()
            }
            ctx.restoreGState()

            if useHistoryLayer {
                ctx.endTransparencyLayer()
                ctx.restoreGState()
            }

            // Optional heartbeat dots
            if row.heartbeat > 0 {
                let dots = String(repeating: "·", count: row.heartbeat)
                let dotAttr = makeAttributedString(dots, font: regularFont, tracking: 0)
                let dotLine = CTLineCreateWithAttributedString(dotAttr)
                let dotOrigin = CGPoint(x: row.originX + row.width + 8.0, y: row.baselineY)
                let dotPath = glyphPath(for: dotLine, origin: dotOrigin, widthScale: 1.0)
                if !dotPath.isEmpty {
                    ctx.saveGState()
                    ctx.addPath(dotPath)
                    ctx.setFillColor(cgColor("#FFFFFF", alpha: 0.58))
                    ctx.fillPath()
                    ctx.restoreGState()
                }
            }
        }
        _ = blockTopY
    }

    static func renderSnapshotPNG(size: CGSize, state: OverlayRenderState, outputPath: String) -> Bool {
        let scale: CGFloat = 2.0
        let pixelW = max(1, Int(round(size.width * scale)))
        let pixelH = max(1, Int(round(size.height * scale)))
        let colorSpace = CGColorSpaceCreateDeviceRGB()
        let bitmapInfo = CGImageAlphaInfo.premultipliedLast.rawValue | CGBitmapInfo.byteOrder32Big.rawValue
        guard let ctx = CGContext(
            data: nil,
            width: pixelW,
            height: pixelH,
            bitsPerComponent: 8,
            bytesPerRow: pixelW * 4,
            space: colorSpace,
            bitmapInfo: bitmapInfo
        ) else {
            return false
        }
        ctx.scaleBy(x: scale, y: scale)
        draw(in: ctx, size: size, state: state)
        guard let cgImage = ctx.makeImage() else { return false }
        let rep = NSBitmapImageRep(cgImage: cgImage)
        guard let pngData = rep.representation(using: .png, properties: [:]) else { return false }
        do {
            try pngData.write(to: URL(fileURLWithPath: outputPath))
            return true
        } catch {
            return false
        }
    }
}

// MARK: - Native Transparent AppKit View & Window

private final class SubtitleCanvasView: NSView {
    var renderState = OverlayRenderState() {
        didSet { needsDisplay = true }
    }
    var onGeometryChanged: (() -> Void)?
    var onCloseRequested: (() -> Void)?

    private var dragStartMouse: NSPoint = .zero
    private var dragStartFrame: NSRect = .zero
    private var resizing: Bool = false

    override var isOpaque: Bool { false }

    override func draw(_ dirtyRect: NSRect) {
        guard let ctx = NSGraphicsContext.current?.cgContext else { return }
        SubtitleRenderer.draw(in: ctx, size: bounds.size, state: renderState)
    }

    override func mouseDown(with event: NSEvent) {
        guard let win = window else { return }
        let loc = convert(event.locationInWindow, from: nil)
        dragStartMouse = NSEvent.mouseLocation
        dragStartFrame = win.frame
        // Bottom-right 24x24 corner initiates resize; anywhere else drags window.
        resizing = (loc.x >= bounds.width - 24 && loc.y <= 24)
    }

    override func mouseDragged(with event: NSEvent) {
        guard let win = window else { return }
        let cur = NSEvent.mouseLocation
        let dx = cur.x - dragStartMouse.x
        let dy = cur.y - dragStartMouse.y
        if resizing {
            let newW = max(480, dragStartFrame.width + dx)
            let newH = max(180, dragStartFrame.height - dy)
            let newY = dragStartFrame.maxY - newH
            win.setFrame(NSRect(x: dragStartFrame.origin.x, y: newY, width: newW, height: newH), display: true)
        } else {
            win.setFrameOrigin(NSPoint(x: dragStartFrame.origin.x + dx, y: dragStartFrame.origin.y + dy))
        }
    }

    override func mouseUp(with event: NSEvent) {
        onGeometryChanged?()
    }

    override func rightMouseDown(with event: NSEvent) {
        let menu = NSMenu(title: "字幕窗口")
        let closeItem = NSMenuItem(title: "关闭字幕窗口并停止", action: #selector(handleCloseMenu), keyEquivalent: "")
        closeItem.target = self
        menu.addItem(closeItem)
        NSMenu.popUpContextMenu(menu, with: event, for: self)
    }

    @objc private func handleCloseMenu() {
        onCloseRequested?()
    }
}

private final class SubtitleOverlayWindow: NSWindow {
    override var canBecomeKey: Bool { true }
    override var canBecomeMain: Bool { false }
}

// MARK: - Geometry conversion (Top-Left Tk <-> Bottom-Left AppKit)

private func primaryScreenHeight() -> CGFloat {
    NSScreen.screens.first?.frame.height ?? 900.0
}

private func parseGeometry(_ spec: String) -> GeometryRecord {
    // Format: WxH+X+Y (X/Y can be negative)
    let pattern = #"^\s*(\d+)x(\d+)([+-]\d+)([+-]\d+)\s*$"#
    if let regex = try? NSRegularExpression(pattern: pattern),
       let match = regex.firstMatch(in: spec, range: NSRange(spec.startIndex..., in: spec)),
       match.numberOfRanges == 5 {
        func intAt(_ i: Int) -> Int? {
            guard let r = Range(match.range(at: i), in: spec) else { return nil }
            return Int(spec[r])
        }
        if let w = intAt(1), let h = intAt(2), let x = intAt(3), let y = intAt(4) {
            return GeometryRecord(width: max(480, w), height: max(180, h), x: x, y: y)
        }
    }
    return GeometryRecord(width: 1350, height: 260, x: 45, y: 620)
}

private func appKitRect(fromTopLeft geom: GeometryRecord) -> NSRect {
    let screenH = primaryScreenHeight()
    let cocoaY = screenH - CGFloat(geom.y) - CGFloat(geom.height)
    return NSRect(x: CGFloat(geom.x), y: cocoaY, width: CGFloat(geom.width), height: CGFloat(geom.height))
}

private func topLeftGeometry(fromAppKit frame: NSRect) -> GeometryRecord {
    let screenH = primaryScreenHeight()
    let topY = Int(round(screenH - frame.maxY))
    return GeometryRecord(
        width: max(480, Int(round(frame.width))),
        height: max(180, Int(round(frame.height))),
        x: Int(round(frame.origin.x)),
        y: topY
    )
}

// MARK: - App Controller

private final class OverlayController: NSObject, NSApplicationDelegate {
    var state = OverlayRenderState()
    var geometry = GeometryRecord(width: 1350, height: 260, x: 45, y: 620)
    var geometryFilePath: String?
    var appearanceFilePath: String?
    var windowTitle: String = "Live Interpreter Subtitles"
    var previewMode: Bool = false

    private var window: SubtitleOverlayWindow!
    private var canvas: SubtitleCanvasView!
    private var appearanceTimer: Timer?
    private var lastAppearanceSignature: String?
    private var lastConfiguredGeometry: String = ""

    private func recoverIfCompletelyOffscreen(_ rect: NSRect) -> NSRect {
        let screens = NSScreen.screens
        guard !screens.isEmpty else { return rect }
        if screens.contains(where: { $0.frame.intersects(rect) }) {
            return rect
        }
        let target = NSScreen.main?.visibleFrame ?? screens[0].visibleFrame
        let x = max(target.minX, min(rect.origin.x, max(target.minX, target.maxX - rect.width)))
        let y = max(target.minY, min(rect.origin.y, max(target.minY, target.maxY - rect.height)))
        return NSRect(x: x, y: y, width: rect.width, height: rect.height)
    }

    func applyAppearance(_ app: AppearancePayload) {
        if let v = app.caption_background, !v.isEmpty { state.captionBackground = v }
        if let v = app.caption_align, !v.isEmpty { state.captionAlign = v }
        if let v = app.caption_opacity { state.captionOpacity = max(0, min(100, v)) }
        if let v = app.caption_spacing { state.captionSpacing = CGFloat(max(-4, min(20, v))) }
        if let v = app.caption_width { state.captionWidth = CGFloat(max(50, min(180, v))) }
        if let v = app.caption_corners, !v.isEmpty { state.captionCorners = v }
        if let v = app.caption_presentation, !v.isEmpty { state.captionPresentation = v }
        if let v = app.caption_ink { state.captionInk = v }
        if let v = app.history_ink { state.historyInk = v }
        if let v = app.history_transparency { state.historyTransparency = max(0, min(100, v)) }
        if let v = app.outline_color { state.outlineColor = v }
        if let v = app.outline_percent { state.outlinePercent = CGFloat(max(0, min(250, v))) }
        if let v = app.overlay_font_size, v >= 15 { state.fontSize = CGFloat(v) }
        if let v = app.overlay_show_source { state.showSource = v }
        if let v = app.overlay_color, !v.isEmpty { state.colorHex = v }
        if let v = app.overlay_style, !v.isEmpty { state.style = v }
        if let v = app.overlay_font, !v.isEmpty { state.fontFamily = v }
        if let rawGeom = app.overlay_geometry?.trimmingCharacters(in: .whitespacesAndNewlines),
           !rawGeom.isEmpty, rawGeom != lastConfiguredGeometry {
            lastConfiguredGeometry = rawGeom
            if let win = window {
                let parsed = parseGeometry(rawGeom)
                let frame = recoverIfCompletelyOffscreen(appKitRect(fromTopLeft: parsed))
                win.setFrame(frame, display: true)
                saveGeometry()
            }
        }
    }

    private func reloadAppearanceFileIfChanged() {
        guard let path = appearanceFilePath, !path.isEmpty else { return }
        let url = URL(fileURLWithPath: path)
        guard let attrs = try? FileManager.default.attributesOfItem(atPath: path),
              let mtime = attrs[.modificationDate] as? Date else { return }
        let fileSize = (attrs[.size] as? NSNumber)?.int64Value ?? 0
        let inode = (attrs[.systemFileNumber] as? NSNumber)?.int64Value ?? 0
        let sig = "\(mtime.timeIntervalSince1970)-\(fileSize)-\(inode)"
        if lastAppearanceSignature == sig { return }
        lastAppearanceSignature = sig
        guard let data = try? Data(contentsOf: url),
              let parsed = try? JSONDecoder().decode(AppearancePayload.self, from: data) else { return }
        applyAppearance(parsed)
        canvas?.renderState = state
    }

    private func saveGeometry() {
        guard let path = geometryFilePath, !path.isEmpty, let win = window else { return }
        let geom = topLeftGeometry(fromAppKit: win.frame)
        let url = URL(fileURLWithPath: path)
        try? FileManager.default.createDirectory(at: url.deletingLastPathComponent(), withIntermediateDirectories: true)
        if let data = try? JSONEncoder().encode(geom) {
            try? data.write(to: url, options: .atomic)
        }
    }

    private func notifyClosedAndQuit() {
        saveGeometry()
        if let data = "{\"event\":\"closed\"}\n".data(using: .utf8) {
            FileHandle.standardOutput.write(data)
        }
        NSApp.terminate(nil)
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        // Load persisted geometry if present
        if let path = geometryFilePath,
           let data = try? Data(contentsOf: URL(fileURLWithPath: path)),
           let saved = try? JSONDecoder().decode(GeometryRecord.self, from: data) {
            geometry = saved
        }
        reloadAppearanceFileIfChanged()

        let frame = recoverIfCompletelyOffscreen(appKitRect(fromTopLeft: geometry))
        window = SubtitleOverlayWindow(
            contentRect: frame,
            styleMask: [.borderless],
            backing: .buffered,
            defer: false
        )
        window.title = windowTitle
        window.isOpaque = false
        window.backgroundColor = .clear
        window.hasShadow = false
        window.level = .floating
        window.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary]
        window.ignoresMouseEvents = false
        window.hidesOnDeactivate = false

        canvas = SubtitleCanvasView(frame: NSRect(origin: .zero, size: frame.size))
        canvas.autoresizingMask = [.width, .height]
        canvas.renderState = state
        canvas.onGeometryChanged = { [weak self] in self?.saveGeometry() }
        canvas.onCloseRequested = { [weak self] in self?.notifyClosedAndQuit() }
        window.contentView = canvas
        window.orderFrontRegardless()

        appearanceTimer = Timer.scheduledTimer(withTimeInterval: 0.2, repeats: true) { [weak self] _ in
            self?.reloadAppearanceFileIfChanged()
        }

        if !previewMode {
            startStdinReader()
        }
    }

    private func startStdinReader() {
        DispatchQueue.global(qos: .userInitiated).async { [weak self] in
            let decoder = JSONDecoder()
            while let line = readLine(strippingNewline: true) {
                if line.isEmpty { continue }
                guard let data = line.data(using: .utf8),
                      let frame = try? decoder.decode(FramePayload.self, from: data) else {
                    continue
                }
                DispatchQueue.main.async {
                    guard let self = self else { return }
                    if frame.quit == true {
                        self.saveGeometry()
                        NSApp.terminate(nil)
                        return
                    }
                    if let lines = frame.lines { self.state.lines = lines }
                    if let src = frame.source {
                        self.state.sourceLines = src.isEmpty ? [] : src.components(separatedBy: .newlines)
                    }
                    if let app = frame.appearance { self.applyAppearance(app) }
                    if let c = frame.color, !c.isEmpty { self.state.colorHex = c }
                    if let s = frame.style, !s.isEmpty { self.state.style = s }
                    if let f = frame.font, !f.isEmpty { self.state.fontFamily = f }
                    if let sz = frame.font_size, sz >= 15 { self.state.fontSize = CGFloat(sz) }
                    self.canvas.renderState = self.state
                }
            }
            // EOF on stdin: parent backend exited -> close overlay cleanly.
            DispatchQueue.main.async {
                self?.saveGeometry()
                NSApp.terminate(nil)
            }
        }
    }
}

// MARK: - CLI Parsing & Entry Point

private let cliArgs = Array(CommandLine.arguments.dropFirst())
private func argValue(_ flag: String) -> String? {
    guard let idx = cliArgs.firstIndex(of: flag), idx + 1 < cliArgs.count else { return nil }
    return cliArgs[idx + 1]
}
private func hasFlag(_ flag: String) -> Bool {
    cliArgs.contains(flag)
}

var initialState = OverlayRenderState()
if let v = argValue("--font") { initialState.fontFamily = v }
if let v = argValue("--font-size"), let n = Double(v) { initialState.fontSize = CGFloat(max(15, min(256, n))) }
if let v = argValue("--color") { initialState.colorHex = v }
if let v = argValue("--style") { initialState.style = v }
if let v = argValue("--opacity"), let n = Int(v) { initialState.captionOpacity = max(0, min(100, n)) }
if hasFlag("--show-source") { initialState.showSource = true }

let appearancePath = argValue("--appearance-file")
    ?? ProcessInfo.processInfo.environment["LIVEINTERPRETER_SUBTITLE_APPEARANCE"]
if let path = appearancePath,
   let data = try? Data(contentsOf: URL(fileURLWithPath: path)),
   let parsed = try? JSONDecoder().decode(AppearancePayload.self, from: data) {
    let temp = OverlayController()
    temp.state = initialState
    temp.applyAppearance(parsed)
    initialState = temp.state
}

let geometry = parseGeometry(argValue("--geometry") ?? "980x260+180+600")
let previewMode = hasFlag("--preview")
if previewMode {
    initialState.showSource = true
    initialState.sourceLines = ["仲町あられ「みんな、今日もゆめみたの配信ありがとう！」"]
    initialState.lines = [
        SubtitleLinePayload(text: "上一句历史字幕会柔和压暗，方便区分正在说的最新内容", newest: false, heartbeat: 0),
        SubtitleLinePayload(text: "仲町阿拉蕾「大家今天也谢谢来看梦限大的直播！」", newest: true, heartbeat: 3),
    ]
}

// Optional offscreen PNG snapshot mode for automated visual/pixel tests.
if let snapshotPath = argValue("--render-snapshot") {
    if let text = argValue("--snapshot-text") {
        initialState.lines = text.components(separatedBy: "\\n").enumerated().map { idx, t in
            SubtitleLinePayload(text: t, newest: idx == text.components(separatedBy: "\\n").count - 1, heartbeat: 0)
        }
    }
    if let src = argValue("--snapshot-source") {
        initialState.showSource = !src.isEmpty
        initialState.sourceLines = src.isEmpty ? [] : [src]
    }
    let ok = SubtitleRenderer.renderSnapshotPNG(
        size: CGSize(width: CGFloat(geometry.width), height: CGFloat(geometry.height)),
        state: initialState,
        outputPath: snapshotPath
    )
    exit(ok ? 0 : 1)
}

// Signal handling: terminate cleanly on SIGTERM / SIGINT
signal(SIGINT, SIG_IGN)
signal(SIGTERM, SIG_IGN)
let sigIntSrc = DispatchSource.makeSignalSource(signal: SIGINT, queue: .main)
sigIntSrc.setEventHandler { NSApp.terminate(nil) }
sigIntSrc.resume()
let sigTermSrc = DispatchSource.makeSignalSource(signal: SIGTERM, queue: .main)
sigTermSrc.setEventHandler { NSApp.terminate(nil) }
sigTermSrc.resume()

let app = NSApplication.shared
// Use .accessory so it stays borderless/floating without hijacking menu bar,
// while still being a standard capturable window for OBS / ScreenCaptureKit.
app.setActivationPolicy(.accessory)
private let controller = OverlayController()
controller.state = initialState
controller.geometry = geometry
controller.geometryFilePath = argValue("--geometry-file")
controller.appearanceFilePath = appearancePath
controller.windowTitle = argValue("--title") ?? "Live Interpreter Subtitles"
controller.previewMode = previewMode
app.delegate = controller
app.run()
