import AppKit

extension Zeus {
    var workspacePath: String? {
        guard let file = optionFile("workspace-path"),
            (try? FileManager.default.destinationOfSymbolicLink(atPath: file.path)) == nil,
            let value = try? String(contentsOf: file, encoding: .utf8),
            value.hasPrefix("/"), !value.contains(where: { $0.isNewline })
        else { return nil }
        return value
    }

    func addWorkspaceItems() {
        let saved = workspacePath
        let available = jobs["code"] == nil
        let title =
            saved.map { value in
                let short = value.count > 32 ? "…" + String(value.suffix(31)) : value
                return "VS Code 打开 · " + short
            } ?? "SSH + VS Code 打开工作区"
        add(
            menu, available ? title : "正在打开 VS Code…",
            "chevron.left.forwardslash.chevron.right", "code", enabled: available
        ).toolTip = saved ?? "~/zeus"
        add(
            menu, saved == nil ? "VS Code 打开远程路径…" : "更改工作区路径…",
            "folder.badge.plus", "path", enabled: available)
    }

    func editWorkspacePath() {
        guard let host = active else { return }
        let saved = workspacePath
        let field = NSTextField(frame: NSRect(x: 0, y: 0, width: 360, height: 24))
        field.placeholderString = "/srv/workspace"
        field.stringValue = saved ?? "~/zeus"
        field.setAccessibilityLabel("远程工作区路径")
        let actions = ["保存并打开", "取消"] + (saved == nil ? [] : ["恢复 ~/zeus"])
        while true {
            let result = ask("打开远程目录", "填写 \(host.name) 上已有的绝对路径。打开后会记住，下次从顶栏直接进入。", actions, view: field)
            guard result == 0 || result == 2, active?.id == host.id else { return }
            let path =
                result == 2 ? "~/zeus" : field.stringValue.trimmingCharacters(in: .whitespacesAndNewlines)
            guard
                path == "~/zeus"
                    || (path.hasPrefix("/") && !path.split(separator: "/").contains("..")
                        && !path.contains(where: { $0.isNewline }))
            else {
                message("请检查工作区路径", "填写以 / 开头的远端目录，或使用默认的 ~/zeus。")
                continue
            }
            run("code", [path])
            return
        }
    }

    var registry: URL {
        store.state(active ?? Host()).appendingPathComponent("projects.json")
    }
    func syncMenu() -> NSMenu {
        let sub = NSMenu(title: "工程同步")
        sub.autoenablesItems = false
        let items =
            (try? JSONDecoder().decode([String: String].self, from: Data(contentsOf: registry))) ?? [:]
        for name in items.keys.sorted(by: { $0.localizedStandardCompare($1) == .orderedAscending }) {
            let modes = NSMenu(title: name)
            modes.autoenablesItems = false
            add(modes, "Mac → Ubuntu…", "arrow.right", "repos/push/" + name)
            add(modes, "Ubuntu → Mac…", "arrow.left", "repos/pull/" + name)
            add(modes, "双向同步…", "arrow.left.arrow.right", "repos/both/" + name)
            add(sub, name, "folder").submenu = modes
        }
        if !items.isEmpty { sub.addItem(.separator()) }
        add(sub, "添加 Mac 工程…", "folder.badge.plus", "repos-add")
        add(sub, "绑定已有工程…", "link", "repos-bind")
        return sub
    }
    func chooseWorkspace(binding: Bool = false) {
        let picker = NSOpenPanel()
        picker.canChooseFiles = false
        picker.canChooseDirectories = true
        picker.canCreateDirectories = false
        picker.allowsMultipleSelection = false
        picker.directoryURL = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("zeus")
        picker.title = "选择要同步到 Ubuntu 的 Mac 工程"
        picker.message = "选择 ~/zeus 下的工程目录。确认预览后，Ubuntu 将在 ~/zeus 下新增同名目录。"
        picker.prompt = "预览同步"
        if binding {
            picker.title = "绑定两端已有的同名工程"
            picker.message = "只登记两端目录，保留所有文件。绑定后仍需预览并手动选择同步方向。"
            picker.prompt = "选择目录"
        }
        NSApp.activate(ignoringOtherApps: true)
        if picker.runModal() == .OK, let target = picker.url {
            if binding {
                if ask(
                    "确认绑定现有工程？",
                    target.path + "\n" + (active?.endpoint ?? "") + "  ·  ~/zeus/" + target.lastPathComponent
                        + "\n\n请确认两端工程对应。不会修改工程文件。", ["取消", "绑定"]) == 1
                {
                    run("repos", ["bind", target.path])
                }
            } else {
                run("repos", ["preview", "new", target.path])
            }
        }
    }
    struct Report: Decodable {
        var title: String
        var body: String
        var token: String?
        var added: String?
    }
    func workspaceResult(_ ok: Bool, _ text: String) {
        guard ok,
            let result = try? JSONDecoder().decode(
                Report.self, from: Data((text.split(separator: "\n").last.map(String.init) ?? text).utf8))
        else {
            message("同步未完成", String(text.suffix(440)))
            return
        }
        if let item = result.added, !item.isEmpty {
            if !lastList.contains(item) {
                lastList.append(item)
                lastList.sort()
            }
            refresh(force: true)
        }
        guard let token = result.token, !token.isEmpty else {
            if result.body.count < 430 {
                message(result.title, result.body)
            } else {
                ask(result.title, "以下是当前工程的检查结果。", ["好"], view: syncDetails(result.body))
            }
            return
        }
        let choice = ask(
            result.title, "目标主机 “\(active?.name ?? "")”  · 请核对工程、方向和文件列表。单向同步可能覆盖目标端同名文件，Git 快进会应用提交中的删除。",
            ["取消", "确认同步"], view: syncDetails(result.body))
        if choice == 1 { run("repos", ["apply", token]) }
    }
    func syncDetails(_ text: String) -> NSView {
        let scroll = NSScrollView(frame: NSRect(x: 0, y: 0, width: 485, height: 290))
        scroll.borderType = .bezelBorder
        scroll.hasVerticalScroller = true
        scroll.autohidesScrollers = true
        let area = NSTextView(
            frame: NSRect(x: 0, y: 0, width: scroll.contentSize.width, height: scroll.contentSize.height))
        area.textContainerInset = NSSize(width: 8, height: 8)
        area.autoresizingMask = [.width]
        area.minSize = NSSize(width: 0, height: scroll.contentSize.height)
        area.maxSize = NSSize(width: CGFloat.greatestFiniteMagnitude, height: CGFloat.greatestFiniteMagnitude)
        area.isVerticallyResizable = true
        area.isHorizontallyResizable = false
        area.textContainer?.widthTracksTextView = true
        area.textContainer?.lineBreakMode = .byCharWrapping
        area.isEditable = false
        area.isSelectable = true
        let style = NSMutableParagraphStyle()
        style.lineSpacing = 3
        let output = NSAttributedString(
            string: text,
            attributes: [
                .font: NSFont.monospacedSystemFont(ofSize: 12, weight: .regular),
                .foregroundColor: NSColor.labelColor, .paragraphStyle: style,
            ])
        area.textStorage?.setAttributedString(output)
        scroll.documentView = area
        area.scrollToBeginningOfDocument(nil)
        return scroll
    }
}
