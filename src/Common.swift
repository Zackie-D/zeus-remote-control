import AppKit
import Darwin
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
    #if TESTBUILD
        var testProgram: String?
    #endif
    let key: String
    init(_ key: String, host: Host, store: HostStore) {
        self.key = key
        var env = ProcessInfo.processInfo.environment
        env["ZEUS_HOST"] = host.alias
        env["ZEUS_HOST_ID"] = host.id
        env["ZEUS_SSH_CONFIG"] = store.config.path
        env["ZEUS_ENDPOINT"] = host.endpoint
        env["ZEUS_STATE"] = store.state(host).path
        env["ZEUS_PROXY_MODE"] = host.route.rawValue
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
    static let proxyDeadline: TimeInterval = 12
    private var timers = [Timer]()
    private(set) var timedOut = false

    // NSApplication may be in its termination run loop. DispatchQueue.main alone
    // does not reliably service callbacks there.
    static func after(_ delay: TimeInterval, repeats: Bool = false, _ action: @escaping () -> Void) -> Timer {
        let timer = Timer(timeInterval: delay, repeats: repeats) { _ in action() }
        RunLoop.main.add(timer, forMode: .common)
        RunLoop.main.add(timer, forMode: .modalPanel)
        return timer
    }
    func disconnect(grace: TimeInterval = 8, forceAfter: TimeInterval = Job.proxyDeadline) {
        guard !stopped else { return }
        stopped = true
        finish()
        guard key == "proxy" && process.isRunning else { return }
        timers = [
            Self.after(grace) { [weak self] in self?.signalProxy(SIGTERM) },
            Self.after(forceAfter) { [weak self] in self?.signalProxy(SIGKILL) },
        ]
    }

    func signalProxy(_ signal: Int32) {
        // Never signal an SSH master, a process group, or an editor.
        guard key == "proxy", stopped, process.isRunning, process.processIdentifier > 1 else { return }
        timedOut = true
        Darwin.kill(process.processIdentifier, signal)
    }
    func start(
        _ extra: [String] = [], secret: String? = nil, onReady: @escaping () -> Void = {},
        onEnd: @escaping (Bool, String) -> Void
    ) {
        process.executableURL = URL(fileURLWithPath: "/usr/bin/python3")
        process.arguments = ["-I", "-B", assets.appendingPathComponent("driver.py").path, key] + extra
        #if TESTBUILD
            if let program = testProgram { process.arguments = ["-IB", "-c", program] }
        #endif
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
            // Descendants may keep the write end open, even after the driver
            // has exited. Drain pending bytes but never wait for their EOF.
            let reader = output.fileHandleForReading
            let fd = reader.fileDescriptor
            var pollFD = pollfd(fd: fd, events: Int16(POLLIN), revents: 0)
            var bytes = [UInt8](repeating: 0, count: 16384)
            var drainUntil: TimeInterval?
            while true {
                if !process.isRunning {
                    let now = ProcessInfo.processInfo.systemUptime
                    if drainUntil == nil { drainUntil = now + 0.25 }
                    if let deadline = drainUntil, now >= deadline { break }
                }
                let n = Darwin.poll(&pollFD, 1, drainUntil == nil ? 150 : 0)
                if n < 0 && errno == EINTR { continue }
                if n == 0 && drainUntil == nil { continue }
                guard n > 0 && pollFD.revents & Int16(POLLIN) != 0 else { break }
                let count = bytes.withUnsafeMutableBytes { Darwin.read(fd, $0.baseAddress, $0.count) }
                if count < 0 && errno == EINTR { continue }
                guard count > 0 else { break }
                lines.append(contentsOf: bytes.prefix(count))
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
            try? reader.close()
            process.waitUntilExit()
            let success = process.terminationStatus == 0
            let text = String(decoding: lines, as: UTF8.self).replacingOccurrences(
                of: "ZEUS_READY\n", with: ""
            ).trimmingCharacters(in: .whitespacesAndNewlines)
            DispatchQueue.main.async { [self] in
                finish()
                timers.forEach { $0.invalidate() }
                timers.removeAll()
                onEnd(success && !timedOut, timedOut ? "已停止本机代理进程。远端清理未确认，请重新连接并运行代理诊断。" : text)
            }
        }
    }
}
