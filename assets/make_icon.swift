// Generates the Alfred workflow icon: a terminal window with tabs and a switch arrow pair.
// Usage: swift assets/make_icon.swift icon.png
import AppKit

let size = 512
let rep = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: size, pixelsHigh: size,
    bitsPerSample: 8, samplesPerPixel: 4, hasAlpha: true, isPlanar: false,
    colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0)!
NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: rep)

func rgb(_ hex: Int) -> NSColor {
    NSColor(deviceRed: CGFloat((hex >> 16) & 255) / 255, green: CGFloat((hex >> 8) & 255) / 255,
            blue: CGFloat(hex & 255) / 255, alpha: 1)
}
func box(_ x: CGFloat, _ y: CGFloat, _ w: CGFloat, _ h: CGFloat, _ r: CGFloat, _ c: NSColor) {
    c.setFill()
    NSBezierPath(roundedRect: NSRect(x: x, y: y, width: w, height: h), xRadius: r, yRadius: r).fill()
}

// Background tile
NSGradient(starting: rgb(0x2b2d45), ending: rgb(0x11111b))!.draw(
    in: NSBezierPath(roundedRect: NSRect(x: 24, y: 24, width: 464, height: 464), xRadius: 104, yRadius: 104),
    angle: -90)

// Tabs: the middle one is active and joins the window body
box(88, 340, 104, 64, 18, rgb(0x585b70))
box(204, 340, 104, 80, 18, rgb(0xcba6f7))
box(320, 340, 104, 64, 18, rgb(0x585b70))
box(80, 92, 352, 280, 30, rgb(0x313244))
box(204, 350, 104, 22, 0, rgb(0xcba6f7))
box(80, 352, 352, 12, 0, rgb(0xcba6f7))

// Switch arrows
func arrow(_ fromX: CGFloat, _ toX: CGFloat, _ y: CGFloat, _ c: NSColor) {
    c.setStroke()
    let p = NSBezierPath()
    p.lineWidth = 30
    p.lineCapStyle = .round
    p.lineJoinStyle = .round
    let head: CGFloat = toX > fromX ? -46 : 46
    p.move(to: NSPoint(x: fromX, y: y)); p.line(to: NSPoint(x: toX, y: y))
    p.move(to: NSPoint(x: toX + head, y: y + 42)); p.line(to: NSPoint(x: toX, y: y))
    p.line(to: NSPoint(x: toX + head, y: y - 42))
    p.stroke()
}
arrow(150, 362, 270, rgb(0xa6e3a1))
arrow(362, 150, 170, rgb(0x89b4fa))

NSGraphicsContext.current?.flushGraphics()
try! rep.representation(using: .png, properties: [:])!.write(to: URL(fileURLWithPath: CommandLine.arguments[1]))
