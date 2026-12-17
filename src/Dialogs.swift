import AppKit

extension Zeus {
    func openWeb() {
        guard NSWorkspace.shared.open(URL(string: "http://127.0.0.1:18080/")!) else {
            message("浏览器没有打开", "可手动访问 http://127.0.0.1:18080/")
            return
        }
    }
    @discardableResult func ask(
        _ title: String, _ description: String, _ actions: [String], view: NSView? = nil
    ) -> Int {
        let alert = NSAlert()
        alert.messageText = title
        alert.informativeText = description
        alert.alertStyle = .informational
        alert.icon = brand
        alert.accessoryView = view
        for action in actions {
            let b = alert.addButton(withTitle: action)
            if action == "取消" || action == "稍后" { b.keyEquivalent = "\u{1b}" }
            if action == "停止桌面" { b.hasDestructiveAction = true }
        }
        NSApp.activate(ignoringOtherApps: true)
        return alert.runModal().rawValue - NSApplication.ModalResponse.alertFirstButtonReturn.rawValue
    }
    func message(_ title: String, _ body: String) { ask(title, body, ["好"]) }
    func showCheck(_ text: String) {
        var lines = [String]()
        var envs = [String]()
        let keys = [
            "Ubuntu": "主机", "项目目录": "工作目录", "Docker": "Docker", "桌面": "虚拟桌面", "代理": "Mac 代理",
            "NVIDIA 运行时": "NVIDIA 运行时",
        ]
        for row in text.split(separator: "\n").map({ String($0).trimmingCharacters(in: .whitespaces) }) {
            if row.contains("MiB") && row.contains(",") {
                let parts = row.components(separatedBy: ", ")
                if parts.count == 3 {
                    lines += ["\(parts[0])", "显存可用   \(parts[1]) / \(parts[2])"]
                    continue
                }
            }
            if row.contains("/miniforge3"), !row.hasPrefix("#"), let e = row.split(separator: " ").first {
                envs.append(String(e))
                continue
            }
            if let k = keys.keys.first(where: { row.hasPrefix($0 + " ") }) {
                var value = String(row.dropFirst(k.count)).trimmingCharacters(in: .whitespaces)
                if value == "active" { value = "运行中" }
                if value == "inactive" { value = "未启动" }
                lines.append((keys[k] ?? k) + "   " + value)
            }
        }
        if !envs.isEmpty { lines.append("Conda   " + envs.joined(separator: "  /  ")) }
        let info = lines.isEmpty ? text : lines.joined(separator: "\n")
        let v = NSTextField(wrappingLabelWithString: info)
        v.font = NSFont.systemFont(ofSize: 13)
        v.isSelectable = true
        v.maximumNumberOfLines = 0
        let para = NSMutableParagraphStyle()
        para.lineSpacing = 5
        v.attributedStringValue = NSAttributedString(
            string: info,
            attributes: [.font: v.font!, .foregroundColor: NSColor.labelColor, .paragraphStyle: para])
        v.preferredMaxLayoutWidth = 340
        v.frame = NSRect(
            x: 0, y: 0, width: 340,
            height: v.cell!.cellSize(forBounds: NSRect(x: 0, y: 0, width: 340, height: 1400)).height + 6)
        if ask(
            "远程主机状态", (active?.name ?? "Zeus Remote") + "  ·  " + (snapshot?.ip ?? "SSH"), ["完成", "复制详情"],
            view: v) == 1
        {
            clearClipboard()
            NSPasteboard.general.clearContents()
            NSPasteboard.general.setString(text, forType: .string)
        }
    }
    func clearClipboard() {
        guard let c = clipboardCount else { return }
        if NSPasteboard.general.changeCount == c { NSPasteboard.general.clearContents() }
        clipboardSource = nil
        clipboardCount = nil
    }
    func showPin(_ name: String) {
        guard let original = pins[name] else { return }
        let native = name == "native"
        let address = native ? "vnc://127.0.0.1:15970" : "vnc://127.0.0.1:15972"
        let title = native ? "Ubuntu 原生桌面已就绪" : "备用虚拟桌面已就绪"
        let info = native ? "这是 Ubuntu 主屏，实体显示器也能看到操作。若出现锁屏，请用 Ubuntu 密码解锁。" : "这是独立的 Xfce 桌面。"
        let box = NSTextField(labelWithString: original)
        box.font = NSFont.monospacedSystemFont(ofSize: 24, weight: .semibold)
        box.isSelectable = true
        box.alignment = .center
        box.frame = NSRect(x: 0, y: 0, width: 268, height: 36)
        let action = ask(
            title, info + "\n\n请在「屏幕共享」粘贴下方临时密码。复制 60 秒后将清除仍在剪贴板中的密码。", ["复制密码并连接", "直接连接", "稍后"], view: box)
        guard original == pins[name], action == 0 || action == 1 else { return }
        if action == 0 {
            let pasteboard = NSPasteboard.general
            pasteboard.clearContents()
            let item = NSPasteboardItem()
            item.setString(original, forType: .string)
            item.setData(Data(), forType: NSPasteboard.PasteboardType("org.nspasteboard.TransientType"))
            item.setData(Data(), forType: NSPasteboard.PasteboardType("org.nspasteboard.ConcealedType"))
            pasteboard.writeObjects([item])
            let count = pasteboard.changeCount
            clipboardSource = name
            clipboardCount = count
            DispatchQueue.main.asyncAfter(deadline: .now() + 60) { [weak self] in
                if self?.clipboardCount == count { self?.clearClipboard() }
            }
        }
        if !NSWorkspace.shared.open(URL(string: address)!) {
            message("无法启动屏幕共享", "请在访达按 ⌘K 并输入 " + address)
        }
    }
}
