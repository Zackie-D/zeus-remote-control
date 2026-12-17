import AppKit
import Foundation

let assets = Bundle.main.resourceURL!
let brand =
    NSImage(contentsOf: assets.appendingPathComponent("Brand.png")) ?? NSImage(
        named: NSImage.applicationIconName)!
let preferences = UserDefaults.standard
var codePath: String {
    let base =
        NSWorkspace.shared.urlForApplication(withBundleIdentifier: "com.microsoft.VSCode")
        ?? URL(fileURLWithPath: "/Applications/Visual Studio Code.app")
    return base.appendingPathComponent("Contents/Resources/app/bin/code").path
}
func label(_ text: String, _ size: CGFloat, _ weight: NSFont.Weight = .regular, color: NSColor = .labelColor)
    -> NSTextField
{
    let v = NSTextField(labelWithString: text)
    v.font = .systemFont(ofSize: size, weight: weight)
    v.textColor = color
    v.lineBreakMode = .byTruncatingTail
    v.maximumNumberOfLines = 1
    return v
}
func lightning() -> NSImage {
    let image = NSImage(size: NSSize(width: 18, height: 18), flipped: false) { _ in
        let p = NSBezierPath()
        p.move(to: .init(x: 11.6, y: 16.6))
        for (x, y) in [(2.5, 8.0), (8.5, 8.0), (5.3, 1.4), (14.5, 10.1), (8.5, 10.1)] {
            p.line(to: .init(x: x, y: y))
        }
        p.close()
        p.lineJoinStyle = .round
        p.lineWidth = 1.25
        NSColor.black.set()
        p.fill()
        p.stroke()
        NSBezierPath(
            roundedRect: .init(x: 11.4, y: 1.2, width: 5.6, height: 1.9), xRadius: 0.95, yRadius: 0.95
        ).fill()
        return true
    }
    image.isTemplate = true
    image.accessibilityDescription = "Zeus"
    return image
}

struct Snapshot: Decodable {
    var ip: String
    var projects: [String]
    var gpu: [Int]
    var nvidia: Bool
    var desktop: Bool
}

final class Header: NSView {
    let host = label("Zeus", 15, .bold)
    let state = label("检查中", 11, .medium, color: .secondaryLabelColor)
    let dot = NSView()
    let details = label("Zeus Remote", 12, .regular, color: .secondaryLabelColor)
    override init(frame: NSRect) {
        super.init(frame: frame)
        let logo = NSImageView()
        logo.image = brand
        logo.imageScaling = .scaleProportionallyUpOrDown
        logo.frame = NSRect(x: 8, y: 7, width: 46, height: 46)
        addSubview(logo)
        host.frame = NSRect(x: 61, y: 31, width: frame.width - 155, height: 20)
        details.frame = NSRect(x: 61, y: 11, width: frame.width - 69, height: 17)
        details.autoresizingMask = [.width]
        state.alignment = .right
        state.autoresizingMask = [.minXMargin]
        dot.wantsLayer = true
        dot.layer?.cornerRadius = 3.5
        dot.autoresizingMask = [.minXMargin]
        for v in [host, details, state, dot] { addSubview(v) }
        refresh(nil, pending: true)
    }
    required init?(coder: NSCoder) { fatalError() }
    func refresh(_ snapshot: Snapshot?, pending: Bool = false) {
        let online = snapshot != nil
        state.stringValue = pending ? "检查中" : (online ? "在线" : "未连接")
        state.sizeToFit()
        state.frame.origin = NSPoint(x: bounds.width - state.frame.width - 14, y: 34)
        dot.frame = NSRect(x: state.frame.minX - 12, y: state.frame.midY - 3.5, width: 7, height: 7)
        dot.layer?.backgroundColor =
            (pending ? NSColor.systemYellow : (online ? .systemGreen : .systemGray)).cgColor
        if let s = snapshot {
            details.stringValue = s.ip
            if let free = s.gpu.first {
                details.stringValue += String(format: "  ·  %.1f GB 显存可用", Double(free) / 1024)
            } else {
                details.stringValue += "  ·  Zeus Remote"
            }
        } else {
            details.stringValue = pending ? "Zeus Remote" : "Zeus Remote  ·  点选「主机状态」排查"
        }
    }
}

// All UI mutations and ownership changes happen on the main thread. Drain output
// continuously so a slow command or a large VS Code sync cannot block AppKit.
final class Job {
    let process = Process()
    let input = Pipe()
    let output = Pipe()
    var stopped = false
    var ready = false
    var proxyPort: Int?
    var closed = false
    let key: String
    init(_ key: String, host: Host, store: HostStore) {
        self.key = key
        var env = ProcessInfo.processInfo.environment
        env["ZEUS_HOST"] = host.alias
        env["ZEUS_SSH_CONFIG"] = store.managed.path
        env["ZEUS_ENDPOINT"] = host.endpoint
        env["ZEUS_STATE"] = store.state(host).path
        env["ZEUS_PROXY_PORT"] = String(host.proxyPort)
        env["ZEUS_CODE"] = codePath
        let helpers = Bundle.main.bundleURL.appendingPathComponent("Contents/Helpers")
        env["ZEUS_INSPECTOR"] = helpers.appendingPathComponent("inspect-source").path
        env["SSH_ASKPASS"] = helpers.appendingPathComponent("ZeusPrompt").path
        env["SSH_ASKPASS_REQUIRE"] = key == "overview" ? "never" : "force"
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        process.environment = env
    }
    func finish() {
        guard !closed else { return }
        closed = true
        try? input.fileHandleForWriting.close()
    }
    func disconnect() {
        stopped = true
        finish()
    }
    func start(
        _ extra: [String] = [], secret: String? = nil, onReady: @escaping () -> Void = {},
        onEnd: @escaping (Bool, String) -> Void
    ) {
        process.executableURL = URL(fileURLWithPath: "/usr/bin/python3")
        process.arguments = ["-I", "-B", assets.appendingPathComponent("driver.py").path, key] + extra
        process.currentDirectoryURL = FileManager.default.homeDirectoryForCurrentUser
        process.standardInput = input
        process.standardOutput = output
        process.standardError = output
        do {
            try process.run()
            if let s = secret { try? input.fileHandleForWriting.write(contentsOf: Data((s + "\n").utf8)) }
            if !["proxy", "display", "native", "mujoco"].contains(key) { finish() }
        } catch {
            finish()
            DispatchQueue.main.async { onEnd(false, error.localizedDescription) }
            return
        }
        DispatchQueue.global(qos: .userInitiated).async { [self] in
            var lines = Data()
            var gotReady = false
            while true {
                let block = output.fileHandleForReading.availableData
                if block.isEmpty { break }
                lines.append(block)
                if !gotReady && lines.range(of: Data("ZEUS_READY\n".utf8)) != nil {
                    gotReady = true
                    let proxyLine = String(decoding: lines, as: UTF8.self).split(separator: "\n").first(
                        where: { $0.hasPrefix("ZEUS_PORT=") })
                    let allocated = proxyLine.flatMap { Int($0.dropFirst(10)) }
                    DispatchQueue.main.async { [self] in
                        guard !stopped else { return }
                        proxyPort = allocated
                        ready = true
                        onReady()
                    }
                }
                if lines.count > 1024 * 1024 { lines = Data(lines.suffix(65536)) }
            }
            process.waitUntilExit()
            let success = process.terminationStatus == 0
            let text = String(decoding: lines, as: UTF8.self).replacingOccurrences(
                of: "ZEUS_READY\n", with: ""
            ).trimmingCharacters(in: .whitespacesAndNewlines)
            DispatchQueue.main.async { [self] in
                finish()
                onEnd(success, text)
            }
        }
    }
}
