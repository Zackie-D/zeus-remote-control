import AppKit

// OpenSSH invokes this helper for explicit, foreground requests only.
// stdout is connected to OpenSSH's private pipe. Nothing is persisted.
guard CommandLine.arguments.count == 2, let endpoint = ProcessInfo.processInfo.environment["ZEUS_ENDPOINT"]
else { exit(1) }
// Keep AppKit input-method diagnostics out of ssh stderr.
if let null = FileHandle(forWritingAtPath: "/dev/null") { dup2(null.fileDescriptor, STDERR_FILENO) }
let app = NSApplication.shared
app.setActivationPolicy(.accessory)
let prompt = CommandLine.arguments[1]
let confirm =
    ProcessInfo.processInfo.environment["SSH_ASKPASS_PROMPT"] == "confirm" || prompt.contains("yes/no")
let alert = NSAlert()
alert.messageText = confirm ? "核对 SSH 主机指纹" : "SSH 身份验证"
alert.informativeText = endpoint + "\n\n" + String(prompt.prefix(1500))
let field = NSSecureTextField(frame: NSRect(x: 0, y: 0, width: 355, height: 24))
if !confirm {
    field.placeholderString = "输入密码或密钥口令，仅交给 SSH"
    alert.accessoryView = field
    alert.window.initialFirstResponder = field
}
_ = alert.addButton(withTitle: confirm ? "取消" : "连接")
let second = alert.addButton(withTitle: confirm ? "信任此主机" : "取消")
if !confirm { second.keyEquivalent = "\u{1b}" }
app.activate(ignoringOtherApps: true)
let result = alert.runModal()
if confirm {
    guard result == .alertSecondButtonReturn else { exit(1) }
    print("yes")
} else {
    guard result == .alertFirstButtonReturn else { exit(1) }
    FileHandle.standardOutput.write(Data((field.stringValue + "\n").utf8))
    field.stringValue = ""
}
