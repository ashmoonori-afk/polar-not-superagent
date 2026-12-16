// The voice loop's on-screen orb: a small click-through panel at the bottom centre of the screen.
// Reads one JSON object per line on stdin: {"state": "listening|thinking|speaking|idle", "text": "...", "note": "..."}
// or {"level": 0.0-1.0}. Nothing runs while it is hidden: no timers, only the blocking stdin read.
import AppKit

final class Orb: NSView {
    let dot = CALayer()
    override init(frame: NSRect) {
        super.init(frame: frame)
        wantsLayer = true
        dot.frame = bounds.insetBy(dx: 6, dy: 6)
        dot.cornerRadius = dot.frame.width / 2
        layer?.addSublayer(dot)
    }
    required init?(coder: NSCoder) { nil }
}

final class Hud: NSObject {
    let panel: NSPanel
    let orb = Orb(frame: NSRect(x: 16, y: 14, width: 44, height: 44))
    let stateLabel = NSTextField(labelWithString: "")
    let caption = NSTextField(labelWithString: "")
    var hideWork: DispatchWorkItem?
    var state = "idle"
    let calm = NSWorkspace.shared.accessibilityDisplayShouldReduceMotion
    let words = ["listening": "듣는 중", "thinking": "생각 중", "speaking": "말하는 중"]
    let colors: [String: NSColor] = ["listening": .systemBlue, "thinking": .systemPurple, "speaking": .systemGreen]

    override init() {
        let size = NSSize(width: 440, height: 72)
        let screen = NSScreen.main?.visibleFrame ?? NSRect(x: 0, y: 0, width: 1440, height: 900)
        let origin = NSPoint(x: screen.midX - size.width / 2, y: screen.minY + 24)
        panel = NSPanel(contentRect: NSRect(origin: origin, size: size), styleMask: [.borderless, .nonactivatingPanel],
                        backing: .buffered, defer: false)
        super.init()
        panel.level = .statusBar
        panel.collectionBehavior = [.canJoinAllSpaces, .stationary, .ignoresCycle, .fullScreenAuxiliary]
        panel.ignoresMouseEvents = true  // never takes a click or focus away from the work underneath
        panel.isOpaque = false
        panel.backgroundColor = .clear
        panel.hasShadow = true
        let card = NSView(frame: NSRect(origin: .zero, size: size))
        card.appearance = NSAppearance(named: .darkAqua)
        card.wantsLayer = true
        card.layer?.cornerRadius = 20
        // A near-opaque dark card instead of blur: white text keeps its contrast over any desktop.
        card.layer?.backgroundColor = NSColor(white: 0.09, alpha: 0.88).cgColor
        stateLabel.frame = NSRect(x: 72, y: 40, width: 352, height: 16)
        stateLabel.font = .systemFont(ofSize: 12, weight: .medium)
        stateLabel.textColor = .secondaryLabelColor
        caption.frame = NSRect(x: 72, y: 14, width: 352, height: 22)
        caption.font = .systemFont(ofSize: 15)
        caption.textColor = .labelColor
        caption.lineBreakMode = .byTruncatingHead  // a long answer keeps its newest words
        for view in [orb, stateLabel, caption] { card.addSubview(view) }
        panel.contentView = card
        panel.alphaValue = 0
    }

    func handle(_ message: [String: Any]) {
        if let level = message["level"] as? Double {
            guard state == "listening" || state == "speaking", !calm else { return }
            // Size follows the sound directly: it shows the orb hears you, or is the one talking.
            let scale = 1.0 + 0.35 * min(max(level, 0), 1)
            CATransaction.begin()
            CATransaction.setAnimationDuration(0.08)
            orb.dot.setAffineTransform(CGAffineTransform(scaleX: scale, y: scale))
            CATransaction.commit()
            return
        }
        guard let next = message["state"] as? String else { return }
        state = next
        if let text = message["text"] as? String { caption.stringValue = text }
        if next == "listening" && caption.stringValue.isEmpty { caption.stringValue = "말씀하세요" }
        let note = message["note"] as? String ?? ""
        stateLabel.stringValue = [words[next] ?? "", note].filter { !$0.isEmpty }.joined(separator: " · ")
        orb.dot.backgroundColor = (colors[next] ?? .systemGray).cgColor
        orb.dot.removeAllAnimations()
        orb.dot.setAffineTransform(.identity)
        hideWork?.cancel()
        if next == "idle" {
            let work = DispatchWorkItem { [weak self] in self?.fade(in: false) }
            hideWork = work
            DispatchQueue.main.asyncAfter(deadline: .now() + 3, execute: work)
            return
        }
        if next == "thinking" && !calm {
            // A slow pulse while it waits on the brain: still working, nothing to do yet.
            let pulse = CABasicAnimation(keyPath: "opacity")
            pulse.fromValue = 1.0
            pulse.toValue = 0.55
            pulse.duration = 0.6
            pulse.autoreverses = true
            pulse.repeatCount = .infinity
            pulse.timingFunction = CAMediaTimingFunction(name: .easeInEaseOut)
            orb.dot.add(pulse, forKey: "pulse")
        }
        fade(in: true)
    }

    func fade(in showing: Bool) {
        if showing && panel.alphaValue == 1 { return }
        if showing { panel.orderFrontRegardless() }
        guard !calm else {
            panel.alphaValue = showing ? 1 : 0
            if !showing { panel.orderOut(nil) }
            return
        }
        // Appear: fade and rise 8 px, ease-out 200 ms. Leave: fade, ease-in 150 ms, a little shorter than arriving.
        var frame = panel.frame
        if showing {
            frame.origin.y -= 8
            panel.setFrame(frame, display: false)
            frame.origin.y += 8
        }
        NSAnimationContext.runAnimationGroup({ context in
            context.duration = showing ? 0.2 : 0.15
            context.timingFunction = CAMediaTimingFunction(name: showing ? .easeOut : .easeIn)
            panel.animator().alphaValue = showing ? 1 : 0
            if showing { panel.animator().setFrame(frame, display: true) }
        }, completionHandler: { [weak self] in
            if !showing { self?.panel.orderOut(nil) }
        })
    }
}

let app = NSApplication.shared
app.setActivationPolicy(.accessory)
let hud = Hud()
FileHandle.standardError.write("HUD window \(hud.panel.windowNumber)\n".data(using: .utf8)!)
DispatchQueue.global().async {
    while let line = readLine() {
        guard let data = line.data(using: .utf8),
              let message = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else { continue }
        DispatchQueue.main.async { hud.handle(message) }
    }
    DispatchQueue.main.async { NSApp.terminate(nil) }  // the voice loop is gone
}
app.run()
