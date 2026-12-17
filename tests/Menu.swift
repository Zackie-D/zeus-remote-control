import AppKit

extension Zeus {
    // Run only inside the test bundle. Never read or change real profiles.
    func verify() {
        do {
            let home = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
            store = HostStore(home: home)
            defer { try? FileManager.default.removeItem(at: home) }
            rebuild()
            precondition(menu.item(withTitle: "添加主机…")?.isEnabled == true)
            precondition(menu.item(withTitle: "工程同步") == nil)
            let desktop = Host(name: "测试工作站", address: "192.0.2.12", port: 2222, user: "dev")
            let editor = HostEditor(desktop)
            let parsed = try editor.value()
            precondition(parsed == desktop)
            precondition(editor.useProxy.state == .off)
            editor.useProxy.state = .on
            let trusted = try editor.value()
            precondition(trusted.proxyEnabled == true && trusted.proxyPort == 7897)
            editor.useProxy.state = .off
            editor.auth.selectedSegment = 1
            editor.update()
            precondition(!editor.key.isEnabled)
            editor.kind.selectedSegment = 1
            editor.address.stringValue = "example.invalid"
            let cloud = try editor.value()
            precondition(!cloud.desktop && cloud.password && cloud.id != desktop.id)
            precondition(cloud.proxyEnabled != true)
            let list = HostList(hosts: [trusted, cloud], selected: desktop.id)
            try activate(list, connect: false)
            precondition(proxyPreference)
            precondition(!compressionEnabled)
            try store.write(Data("1".utf8), compressionFlag!)
            rebuild()
            precondition(compressionEnabled)
            precondition(menu.item(withTitle: "工具与设置")?.submenu?.item(withTitle: "SSH 传输压缩")?.state == .on)
            precondition(menu.item(withTitle: "重新连接 Mac 代理") != nil)
            precondition(menu.item(withTitle: "诊断 VS Code 与代理…") != nil)
            precondition(menu.item(withTitle: "Ubuntu 原生桌面") != nil)
            precondition(menu.item(withTitle: "切换主机")?.submenu?.items.first?.state == .on)
            precondition(menu.item(withTitle: "工具与设置")?.submenu?.item(withTitle: "无屏备用桌面 · Xfce") != nil)
            let reg = registry
            try store.write(Data("{\"Demo\":\"Demo\"}".utf8), reg)
            precondition(syncMenu().item(withTitle: "Demo")?.submenu?.numberOfItems == 3)
            precondition(syncMenu().item(withTitle: "绑定已有工程…") != nil)
            lastList = ["Demo"]
            try activate(HostList(hosts: list.hosts, selected: cloud.id), connect: false)
            precondition(!proxyPreference && !compressionEnabled)
            precondition(menu.item(withTitle: "工具与设置")?.submenu?.item(withTitle: "SSH 传输压缩")?.state == .off)
            precondition(menu.item(withTitle: "保持 Mac 代理通道") != nil)
            precondition(menu.item(withTitle: "Ubuntu 原生桌面") == nil)
            precondition(menu.item(withTitle: "SSH + VS Code 打开工作区")?.isEnabled == true)
            precondition(syncMenu().item(withTitle: "Demo") == nil && lastList.isEmpty && reg != registry)
            precondition(menu.item(withTitle: "工具与设置")?.submenu?.item(withTitle: "一键配置 SSH 和 VS Code") != nil)
            if let path = ProcessInfo.processInfo.environment["ZEUS_TEST_PREVIEW"] {
                let frame = NSRect(x: 0, y: 0, width: 458, height: 344)
                let view = NSView(frame: frame)
                view.wantsLayer = true
                view.layer?.backgroundColor = NSColor.windowBackgroundColor.cgColor
                editor.frame.origin = NSPoint(x: 20, y: 20)
                view.addSubview(editor)
                let window = NSWindow(
                    contentRect: frame, styleMask: [.borderless], backing: .buffered, defer: false)
                window.contentView = view
                window.displayIfNeeded()
                let rep = view.bitmapImageRepForCachingDisplay(in: frame)!
                view.cacheDisplay(in: frame, to: rep)
                try rep.representation(using: .png, properties: [:])!.write(to: URL(fileURLWithPath: path))
            }
            print("PASS AppKit host editor, menu variants, switch, sync isolation")
        } catch { fatalError(error.localizedDescription) }
        exit(0)
    }
}
