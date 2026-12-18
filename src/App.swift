import AppKit
import ServiceManagement

final class Zeus: NSObject, NSApplicationDelegate, NSMenuDelegate {
    let menu = NSMenu(title: "Zeus")
    let projects = NSMenu(title: "工程")
    let header = Header(frame: NSRect(x: 0, y: 0, width: 324, height: 60))
    var bar: NSStatusItem!
    var jobs = [String: Job]()
    var snapshot: Snapshot?
    var pins = [String: String]()
    var clipboardCount: Int?
    var clipboardSource: String?
    var lastQuery = Date.distantPast
    var lastList = [String]()
    var store = HostStore(home: FileManager.default.homeDirectoryForCurrentUser)
    var profiles = HostList()
    var paused = false
    var afterProxyReady: (() -> Void)?
    var afterProxyUnavailable: (() -> Void)?
    var afterProxyClose: (() -> Void)?
    var installing = false
    var waitingFor: URL?
    var loadFailure = false
    var quitting = false
    private var forceQuitRequested = false
    private var exitTimer: Timer?
    #if TESTBUILD
        var testProxy: String?
    #endif
    var menuVisible = false
    func verifyNote(_ text: String) {
        if CommandLine.arguments.contains("--verify-menu") {
            FileHandle.standardOutput.write(Data((text + "\n").utf8))
        }
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        // This Mac has a crowded menu bar. Seed just this item's initial location
        // on the clock side of the camera cutout; a manual Command-drag wins.
        preferences.register(defaults: ["NSStatusItem Preferred Position ZeusRemoteMenuBar": 315])
        bar = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
        bar.autosaveName = "ZeusRemoteMenuBar"
        bar.button?.image = lightning()
        bar.button?.setAccessibilityLabel("Zeus 远程开发")
        bar.button?.toolTip = "Zeus Remote"
        menu.autoenablesItems = false
        projects.autoenablesItems = false
        menu.delegate = self
        projects.delegate = self
        bar.menu = menu
        #if TESTBUILD
            verify()
        #else
            do { profiles = try store.load() } catch {
                loadFailure = true
                message("无法读取主机列表", "已保留原文件。请检查配置后重新打开 Zeus Remote。\n" + error.localizedDescription)
            }
            rebuild()
            if active != nil {
                refresh(force: true)
                if proxyPreference { whenProxyAvailable { [weak self] in self?.refresh(force: true) } }
            } else if !loadFailure {
                DispatchQueue.main.async { self.editHost(nil) }
            }
        #endif
    }
    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        if !flag && !menuVisible { bar.button?.performClick(nil) }
        return true
    }
    func menuNeedsUpdate(_ menu: NSMenu) {
        if menu === projects { makeProjects() } else if menu === self.menu && !menuVisible { rebuild() }
    }
    func menuWillOpen(_ menu: NSMenu) {
        if menu === self.menu {
            menuVisible = true
            refresh()
        }
    }
    func menuDidClose(_ menu: NSMenu) {
        if menu === self.menu { menuVisible = false }
    }
    @discardableResult func add(
        _ target: NSMenu, _ title: String, _ symbol: String, _ command: String = "", enabled: Bool = true
    ) -> NSMenuItem {
        let item = NSMenuItem(
            title: title, action: command.isEmpty ? nil : #selector(pick(_:)), keyEquivalent: "")
        item.target = self
        item.representedObject = command
        item.isEnabled = enabled
        if let image = NSImage(systemSymbolName: symbol, accessibilityDescription: nil) {
            let icon = image.withSymbolConfiguration(.init(pointSize: 14, weight: .regular)) ?? image
            icon.isTemplate = true
            item.image = icon
        }
        target.addItem(item)
        return item
    }
    func makeProjects() {
        projects.removeAllItems()
        for name in lastList {
            add(projects, name, "folder", "project/" + name).toolTip = "用 VS Code 打开 ~/zeus/" + name
        }
        if lastList.isEmpty { add(projects, "暂无工程", "folder", enabled: false) }
    }
    func rebuild() {
        menu.removeAllItems()
        let top = NSMenuItem()
        top.view = header
        menu.addItem(top)
        menu.addItem(.separator())
        if let host = active {
            header.host.stringValue = host.name
            add(menu, "切换主机", "server.rack").submenu = hostMenu()
            add(
                menu, jobs["connect"] != nil ? "连接中…" : (paused || snapshot == nil ? "连接主机" : "重新检查连接"),
                "arrow.triangle.2.circlepath", "connect", enabled: jobs["connect"] == nil)
            add(menu, "断开当前连接", "bolt.slash", "disconnectHost", enabled: !paused || busy)
            menu.addItem(.separator())
            add(
                menu, installing ? "正在等待终端配置…" : (host.desktop ? "一键配置 Ubuntu 并访问桌面…" : "配置 Ubuntu 开发环境…"),
                "wand.and.stars", "bootstrap", enabled: !busy)
            if installing { add(menu, "停止等待终端任务…", "xmark.circle", "cancelWait") }
        } else {
            header.host.stringValue = "Zeus Remote"
            header.state.stringValue = "开始"
            header.details.stringValue = "管理 Ubuntu 桌面和 Linux 服务器"
            add(menu, "添加主机…", "plus.circle", "addHost", enabled: !loadFailure)
        }
        if active != nil {
            add(
                menu, jobs["code"] == nil ? "SSH + VS Code 打开工作区" : "正在打开 VS Code…",
                "chevron.left.forwardslash.chevron.right", "code", enabled: jobs["code"] == nil)
            add(menu, "VS Code 打开远程路径…", "folder.badge.plus", "path", enabled: jobs["code"] == nil)
            makeProjects()
            add(menu, "打开工程", "folder", enabled: jobs["code"] == nil).submenu = projects
            add(
                menu, jobs["repos"] == nil ? "工程同步" : "正在处理同步…", "arrow.left.arrow.right",
                enabled: jobs["repos"] == nil
            ).submenu = syncMenu()
            add(
                menu,
                NSWorkspace.shared.urlForApplication(withBundleIdentifier: "com.googlecode.iterm2") == nil
                    ? "SSH 终端 · Terminal" : "SSH 终端 · iTerm2", "terminal", "ssh")
            menu.addItem(.separator())
            let web = jobs["mujoco"]
            let stream = jobs["moonlight"]
            if active?.desktop == true {
                if let x = jobs["native"] {
                    add(
                        menu, x.ready ? "重新连接 Ubuntu 原生桌面" : "正在连接原生桌面…", "display", "native",
                        enabled: x.ready)
                    add(menu, "断开原生桌面共享", "rectangle.portrait.and.arrow.right", "endNative")
                } else {
                    add(menu, "Ubuntu 原生桌面", "display", "native").toolTip = "用 Mac 屏幕共享操作当前登录的 GNOME 桌面"
                }
                add(
                    menu,
                    stream == nil ? "Moonlight 低延迟串流" : (stream!.ready ? "切换到 Moonlight" : "正在连接 Moonlight…"),
                    "play.rectangle", "moonlight", enabled: stream == nil || stream!.ready
                ).toolTip = "GNOME 桌面 · 1440p · 60 FPS"
                if let x = web {
                    add(menu, x.ready ? "打开 MuJoCo 网页" : "正在启动 MuJoCo…", "cube", "mujoco", enabled: x.ready)
                    add(menu, "结束 MuJoCo 演示", "stop.circle", "endweb")
                } else {
                    add(menu, "MuJoCo 浏览器演示", "cube", "mujoco")
                }
            }
            menu.addItem(.separator())
            addProxyItems()
            add(
                menu, jobs["check"] == nil ? "主机状态" : "正在检查主机…", "gauge.with.dots.needle.50percent", "check",
                enabled: jobs["check"] == nil)
        }
        let tools = NSMenu(title: "工具与设置")
        tools.autoenablesItems = false
        if active != nil {
            add(tools, "编辑主机与端口…", "slider.horizontal.3", "editHost")
            addAdaptiveItems(tools)
            add(
                tools, "一键配置 SSH 和 VS Code", "chevron.left.forwardslash.chevron.right", "code",
                enabled: jobs["code"] == nil)
            add(
                tools, jobs["sync"] == nil ? "同步 VS Code 扩展" : "正在同步扩展…", "arrow.triangle.2.circlepath",
                "sync", enabled: jobs["sync"] == nil)
            add(tools, "验证 Docker GPU 运行时…", "shippingbox", "runtime")
            tools.addItem(.separator())
            if active?.desktop == true {
                add(tools, "安装 Miniforge 与 MuJoCo…", "cube", "conda")
                if let x = jobs["display"] {
                    add(tools, x.ready ? "连接备用虚拟桌面" : "正在启动备用桌面…", "display.2", "display", enabled: x.ready)
                    add(tools, "断开备用桌面隧道", "rectangle.portrait.and.arrow.right", "detach")
                } else {
                    add(tools, "无屏备用桌面 · Xfce", "display.2", "display", enabled: jobs["stop"] == nil)
                }
                add(
                    tools, "停止备用虚拟桌面…", "power", "stop",
                    enabled: jobs["stop"] == nil && (jobs["display"] != nil || snapshot?.desktop != false))
            }
        }
        tools.addItem(.separator())
        let login = SMAppService.mainApp.status
        let loginItem = add(tools, login == .requiresApproval ? "登录时启动 · 待允许…" : "登录时启动", "sunrise", "login")
        loginItem.state = login == .enabled ? .on : (login == .requiresApproval ? .mixed : .off)
        add(tools, "打开配置目录", "folder", "config")
        add(tools, "使用说明", "book", "help")
        add(tools, "版本与更新", "arrow.up.right.square", "update")
        add(menu, "工具与设置", "slider.horizontal.3").submenu = tools
        menu.addItem(.separator())
        if jobs["proxy"] != nil {
            add(menu, "强制退出 Zeus…", "exclamationmark.circle", "forceQuit")
        }
        let quit = add(menu, "退出 Zeus", "power", "quit")
        quit.keyEquivalent = "q"
    }

    func refresh(force: Bool = false) {
        guard !quitting, let host = active, !paused,
            jobs["overview"] == nil && (force || Date().timeIntervalSince(lastQuery) > 6)
        else { return }
        lastQuery = Date()
        if snapshot == nil { header.refresh(nil, pending: true) }
        let j = Job("overview", host: host, store: store)
        jobs["overview"] = j
        j.start(onReady: {}) { [weak self] ok, text in
            guard let self, self.jobs["overview"] === j, self.active?.id == host.id else { return }
            self.jobs["overview"] = nil
            var next: Snapshot?
            if ok, let data = text.split(separator: "\n").last {
                next = try? JSONDecoder().decode(Snapshot.self, from: Data(data.utf8))
            }
            self.verifyNote(
                "Overview returned success=\(ok), parsed=\(next != nil), dirs=\(next?.projects.count ?? 0)")
            self.snapshot = next
            if let x = next { self.lastList = x.projects }
            self.header.refresh(next)
            if next == nil { self.header.details.stringValue = host.endpoint }
            if !self.menuVisible { self.rebuild() }
            self.bar.button?.toolTip =
                next.map { "Zeus · " + host.name + " · " + $0.ip } ?? "Zeus · 暂时无法连接 Ubuntu"
        }
    }
    @objc func pick(_ item: NSMenuItem) {
        guard let name = item.representedObject as? String else { return }
        DispatchQueue.main.async { [weak self] in self?.choose(name) }
    }
    func choose(_ name: String) {
        guard !quitting else { return }
        switch name {
        case "code": run("code")
        case "ssh": terminalThroughProxyIfNeeded("shell")
        case "addHost": editHost(nil)
        case "editHost": editHost(active)
        case "removeHost": changeHost(nil)
        case let command where command.hasPrefix("select/"): changeHost(String(command.dropFirst(7)))
        case "copyAlias":
            if let alias = active?.alias {
                NSPasteboard.general.clearContents()
                NSPasteboard.general.setString(alias, forType: .string)
            }
        case "path":
            let path = NSTextField(frame: NSRect(x: 0, y: 0, width: 360, height: 24))
            path.placeholderString = "/srv/workspace"
            if ask("打开远程目录", "填写服务器上已有的绝对路径。", ["打开", "取消"], view: path) == 0, path.stringValue.hasPrefix("/")
            {
                run("code", [path.stringValue])
            }
        case "connect": run("connect")
        case "disconnectHost": stopSession()
        case "bootstrap": prepareHost()
        case "cancelWait":
            if ask("停止等待终端？", "终端中的命令会继续执行。Zeus 不再自动连接桌面。", ["取消", "停止等待"]) == 1 {
                installing = false
                waitingFor = nil
            }
        case "config": NSWorkspace.shared.open(store.root)
        case "update":
            if ask(
                "Zeus Remote " + (Bundle.main.infoDictionary?["CFBundleShortVersionString"] as? String ?? ""),
                "打开项目版本记录，在 Mac 上安装新版本即可保留主机和工程配置。", ["关闭", "查看版本"]) == 1
            {
                NSWorkspace.shared.open(URL(string: "https://github.com/Zackie-D/zeus-remote-control/tags")!)
            }
        case "conda":
            if ask("配置 MuJoCo", "在当前主机下载 Miniforge 并创建独立的 mujoco 环境，已有环境将保留。", ["取消", "继续"]) == 1 {
                terminalThroughProxyIfNeeded("conda")
            }
        case "repos-add": chooseWorkspace()
        case "repos-bind": chooseWorkspace(binding: true)
        case let action where action.hasPrefix("repos/"):
            let parts = action.split(separator: "/", maxSplits: 2).map(String.init)
            if parts.count == 3 { run("repos", ["preview", parts[1], parts[2]]) }
        case "check": run("check")
        case "sync": run("sync")
        case "help": NSWorkspace.shared.open(assets.appendingPathComponent("Guide.html"))
        case "runtime":
            if ask("检查 GPU 容器", "将使用已有的 zeus-check:local 镜像验证 NVIDIA 运行时，不下载镜像。", ["取消", "验证"]) == 1 {
                terminal("gpu")
            }
        case "display", "native":
            if jobs[name]?.ready == true {
                showPin(name)
            } else if jobs[name] == nil {
                let alphabet = Array("ABCDEFGHJKMNPQRSTUVWXYZabcdefghjkmnpqrstuvwxyz23456789")
                pins[name] = String((0..<8).map { _ in alphabet.randomElement()! })
                run(name, secret: pins[name])
            }
        case "endNative": disconnect("native")
        case "detach": disconnect("display")
        case "stop":
            if ask("停止备用虚拟桌面？", "这会关闭虚拟桌面里的所有应用，未保存的更改会丢失。仅想断开连接时，请选择「断开备用桌面隧道」。", ["取消", "停止桌面"]) == 1 {
                disconnect("display")
                run("stop")
            }
        case "mujoco":
            if jobs["mujoco"]?.ready == true { openWeb() } else { run("mujoco") }
        case "endweb": disconnect("mujoco")
        case let item where item.hasPrefix("compression/"):
            setCompression(String(item.dropFirst("compression/".count)))
        case "autoOff":
            if ask("关闭当前主机的自动适配？", "仅撤销 Zeus 管理的 VS Code 安装路径，停止自动测速。项目、缓存文件、手动压缩与代理设置保留。", ["取消", "关闭"]) == 1
            {
                run(name)
            }
        case "autoReport", "autoForce": run(name)
        case let action where action.hasPrefix("route/"):
            if let mode = ProxyMode(rawValue: String(action.dropFirst(6))) { chooseProxy(mode) }
        case "proxy": toggleProxy()
        case "diagnose": run("diagnose", [String(jobs["proxy"]?.proxyPort ?? 0)])
        case "moonlight":
            if jobs["moonlight"] == nil {
                run("moonlight")
            } else if let app = NSWorkspace.shared.runningApplications.first(where: {
                $0.executableURL?.lastPathComponent == "Moonlight"
            }) {
                app.activate(options: [])
            }
        case "login": toggleLogin()
        case "forceQuit":
            forceQuitRequested = true
            NSApp.terminate(nil)
            forceQuitRequested = false
        case "quit": NSApp.terminate(nil)
        default:
            if name.hasPrefix("project/") {
                let path = String(name.dropFirst("project/".count))
                if lastList.contains(path) { run("code", [path]) }
            }
        }
    }
    func toggleLogin() {
        do {
            switch SMAppService.mainApp.status {
            case .enabled: try SMAppService.mainApp.unregister()
            case .requiresApproval: SMAppService.openSystemSettingsLoginItems()
            default:
                try SMAppService.mainApp.register()
                if SMAppService.mainApp.status == .requiresApproval {
                    SMAppService.openSystemSettingsLoginItems()
                }
            }
        } catch {
            if ask(
                "手动设置登录项", "macOS 未能自动更改登录项。可在「系统设置 → 通用 → 登录项与扩展」中添加或移除用户「应用程序」文件夹里的 Zeus。",
                ["打开系统设置", "取消"]) == 0
            {
                SMAppService.openSystemSettingsLoginItems()
            }
        }
    }
    func disconnect(_ name: String) {
        jobs[name]?.disconnect()
        if pins.removeValue(forKey: name) != nil && clipboardSource == name { clearClipboard() }
    }
    func run(_ name: String, _ extra: [String] = [], secret: String? = nil, direct: Bool = false) {
        guard !quitting, let host = active, jobs[name] == nil else { return }
        if !direct && ["code", "sync", "connect", "autoForce"].contains(name) && proxyPreference
            && !proxyOnline
        {
            if name == "code" && jobs["proxy"] == nil {
                afterProxyUnavailable = { [weak self] in
                    guard let self, self.active == host else { return }
                    self.run(name, extra, secret: secret, direct: true)
                }
            }
            whenProxyAvailable { [weak self] in self?.run(name, extra, secret: secret) }
            return
        }
        if !["disconnect", "autoReport", "autoOff"].contains(name) { paused = false }
        let work = Job(name, host: host, store: store)
        #if TESTBUILD
            if name == "proxy" { work.testProgram = testProxy }
        #endif
        jobs[name] = work
        work.start(
            extra, secret: secret,
            onReady: { [weak self, weak work] in
                guard let self, let work, self.jobs[name] === work, !self.quitting else { return }
                switch name {
                case "mujoco":
                    self.openWeb()
                case "display", "native": self.showPin(name)
                case "proxy": self.proxyStarted()
                default: break
                }
            },
            onEnd: { [weak self, weak work] ok, text in
                guard let self, let job = work, self.jobs[name] === job else { return }
                self.jobs[name] = nil
                if self.pins.removeValue(forKey: name) != nil && self.clipboardSource == name {
                    self.clearClipboard()
                }
                if name == "stop" || name == "display" { self.lastQuery = .distantPast }
                if name == "proxy" {
                    if !self.menuVisible { self.rebuild() }
                    self.afterProxyReady = nil
                    let fallback = self.afterProxyUnavailable
                    self.afterProxyUnavailable = nil
                    let callback = self.afterProxyClose
                    self.afterProxyClose = nil
                    if self.quitting {
                        self.completeQuit()
                        return
                    }
                    if let fallback, !job.stopped, !ok {
                        let note = String(text.suffix(300)) + "\n可以只用 SSH 打开工作区。远程插件将使用已有网络配置，本次操作不会修改代理偏好。"
                        if self.ask("Mac 代理未就绪", note, ["取消", "仅用 SSH 打开"]) == 1 { fallback() }
                        return
                    }
                    if job.stopped {
                        if ok {
                            callback?()
                        } else {
                            let reason = text.isEmpty ? "代理进程意外结束，请重新连接。" : String(text.suffix(360))
                            self.message("代理清理未完成", reason + "\n菜单已恢复，请重试刚才的操作。")
                        }
                        return
                    }
                }
                if self.quitting || job.stopped { return }
                if name == "repos" {
                    self.workspaceResult(ok, text)
                    return
                }
                guard ok else {
                    if name == "connect" {
                        self.header.refresh(nil, pending: false)
                        self.header.details.stringValue = host.endpoint
                    }
                    let hint =
                        name == "native"
                        ? "主桌面需要已登录的 GNOME X11 会话和活动显示输出。无屏时可选「工具与设置 → 无屏备用桌面」。"
                        : name == "proxy"
                            ? "请检查本机代理和 SSH 通道。" : "请检查主机、端口和认证方式。可从终端运行 ssh \(host.alias) 排查。"
                    self.message("操作未完成", String(text.suffix(520)) + (text.isEmpty ? "" : "\n\n") + hint)
                    return
                }
                switch name {
                case "connect", "code":
                    if name == "code" { self.scheduleVerification() }
                    self.refresh(force: true)
                case "autoForce", "autoOff", "autoReport":
                    self.message((self.active?.name ?? "") + " · 自动适配", text)
                case "check": self.showCheck(text)
                case "diagnose": self.message(host.name + " · " + host.route.title, text)
                case "sync":
                    self.message(
                        "VS Code 扩展已同步", "Ubuntu 的工作区扩展已匹配 Mac。可在 VS Code 中执行 Developer: Reload Window 加载更新。")
                case "stop": self.message("已停止备用虚拟桌面", "SSH 和 GNOME 主桌面保持原状。")
                case "proxy", "mujoco", "display": self.message("连接已断开", "需要时可从 Zeus 菜单重新连接。")
                default: break
                }
            })
    }
    private func completeQuit() {
        guard quitting, let timer = exitTimer else { return }
        timer.invalidate()
        exitTimer = nil
        NSApp.reply(toApplicationShouldTerminate: true)
    }

    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        if quitting { return .terminateLater }
        if installing || ["repos", "autoForce", "autoOff"].contains(where: { jobs[$0] != nil }) {
            message("正在处理任务", "请等待本次操作结束，或先停止等待终端。")
            return .terminateCancel
        }
        if jobs["moonlight"] != nil || jobs["sync"] != nil {
            message("仍有任务在运行", "请先结束 Moonlight 串流或等待扩展同步完成。串流断开快捷键为 Control + Option + Shift + Q。")
            return .terminateCancel
        }
        let force = forceQuitRequested
        #if !TESTBUILD
            if ["proxy", "display", "native", "mujoco"].contains(where: { jobs[$0] != nil }) {
                let action = force ? "强制退出 Zeus" : "退出 Zeus"
                let note =
                    force
                    ? "将结束本次代理和隧道，可能来不及恢复远端设置。下次连接时请检查代理。VS Code、iTerm2 和本机代理应用会保持运行。"
                    : "将断开本应用保持的隧道并结束本次演示。Ubuntu 上的虚拟桌面不会被主动关闭。"
                guard ask(action + "？", note, ["取消", action]) == 1 else { return .terminateCancel }
            }
        #endif
        if let proxy = jobs["proxy"] {
            quitting = true
            afterProxyReady = nil
            afterProxyClose = nil
            proxy.disconnect()
            // The main dispatch queue may be blocked inside NSApp.terminate.
            // Observe the process directly in the modal loop in that case.
            let deadline = ProcessInfo.processInfo.systemUptime + (force ? 1 : Job.proxyDeadline)
            exitTimer = Job.after(0.1, repeats: true) { [weak self] in
                guard let self, self.jobs["proxy"] === proxy else { return }
                if proxy.process.isRunning {
                    guard ProcessInfo.processInfo.systemUptime >= deadline else { return }
                    proxy.signalProxy(SIGKILL)
                }
                self.jobs["proxy"] = nil
                self.completeQuit()
            }
            return .terminateLater
        }
        return .terminateNow
    }
    func applicationWillTerminate(_ notification: Notification) {
        quitting = true
        if let host = active { releaseMaster(host) }
        for job in jobs.values { job.disconnect() }
        clearClipboard()
    }
}
