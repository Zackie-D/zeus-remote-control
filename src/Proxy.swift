import AppKit

extension Zeus {
    var proxyOnline: Bool {
        guard let job = jobs["proxy"] else { return false }
        return job.ready && !job.stopped && job.process.isRunning
    }
    var proxyPreference: Bool { (active?.route ?? .off) != .off }

    func proxyDisclosure(_ mode: ProxyMode) -> String {
        mode == .session
            ? "临时设置 Bash 或 Zsh 的启动环境，断开时恢复。"
            : "Zeus 会临时管理该账号的远端 VS Code 代理设置和所选插件的启动入口，保留原程序，断开时恢复。插件启动的子进程也可能继承代理。"
    }

    func addRouteMenu() {
        guard let host = active else { return }
        let routes = NSMenu(title: "代理模式")
        let custom = NSMenu(title: "自定义 AI 插件")
        routes.autoenablesItems = false
        custom.autoenablesItems = false
        let idle = !busy && jobs["disconnect"] == nil && (jobs["proxy"] == nil || proxyOnline)
        let row = add(menu, "代理模式 · " + host.route.title, "slider.horizontal.3", enabled: idle)
        row.submenu = routes
        row.toolTip = host.name + " · " + host.route.details
        for mode in [ProxyMode.off, .ai, .codex, .claude, .extensions, .session] {
            if mode == .codex {
                let group = add(routes, "自定义 AI 插件", "checklist", enabled: idle)
                group.submenu = custom
                group.state = [.claude, .codex].contains(host.route) ? .on : .off
            }
            let list = [.codex, .claude].contains(mode) ? custom : routes
            let entry = add(list, mode.title, "", "route/" + mode.rawValue, enabled: idle)
            entry.toolTip = mode.details
            entry.state = host.route == mode ? .on : .off
        }
    }

    func addProxyItems() {
        addRouteMenu()
        let label: String
        if let job = jobs["proxy"] {
            if job.stopped {
                label = "正在清理代理…"
            } else if let port = job.proxyPort {
                label = "Mac 代理已连接 · \(port)"
            } else {
                label = "正在检查代理通道…"
            }
        } else {
            label = proxyPreference ? "重新连接 Mac 代理" : "保持 Mac 代理通道"
        }
        let entry = add(
            menu, label, "network", "proxy",
            enabled: !busy && jobs["disconnect"] == nil
                && (jobs["proxy"] == nil || proxyOnline))
        entry.state = proxyOnline ? .on : (jobs["proxy"] == nil ? .off : .mixed)
        entry.toolTip = proxyOnline ? "点按关闭并取消当前主机的自动代理" : "连接此主机上次选择的模式，首次默认仅 AI 插件"
        add(
            menu, jobs["diagnose"] == nil ? "诊断 VS Code 与代理…" : "正在检查远程网络…", "stethoscope", "diagnose",
            enabled: jobs["diagnose"] == nil && (jobs["proxy"] == nil || proxyOnline))
    }

    func toggleProxy() {
        guard let host = active else { return }
        chooseProxy(jobs["proxy"] == nil ? host.preferredRoute : .off)
    }

    func chooseProxy(_ mode: ProxyMode) {
        guard canChange(), let host = active, let i = profiles.hosts.firstIndex(of: host) else { return }
        if host.route == mode {
            if mode != .off && jobs["proxy"] == nil { run("proxy") }
            return
        }
        if mode != .off && (host.route == .off || mode == .session || mode == .extensions) {
            let note =
                "\(host.endpoint) 的回环端口将转发到 Mac 的 127.0.0.1:\(host.proxyPort)。同机其他进程也可能访问此端口。\n\n\(mode.details)\n\(proxyDisclosure(mode))"
            guard ask("为 \(host.name) 启用「\(mode.title)」？", note, ["取消", "启用"]) == 1 else { return }
        }
        var next = profiles
        next.hosts[i].proxyEnabled = mode != .off
        if mode != .off { next.hosts[i].proxyMode = mode }
        do { try store.save(next, validateOnly: true) } catch {
            message("代理设置未保存", error.localizedDescription)
            return
        }
        afterProxyStopped { [weak self] in
            guard let self, self.active == host, !self.quitting else { return }
            do {
                try self.store.save(next)
                self.profiles = next
                self.rebuild()
                if mode != .off { self.run("proxy") }
                self.message(
                    "\(host.name) · \(mode.title)",
                    mode.details + "\n\n旧窗口和终端可能保留旧环境。请保存工作后重新打开远端窗口，并在「诊断 VS Code 与代理」中核对。")
            } catch { self.message("代理设置未保存", error.localizedDescription) }
        }
    }

    func whenProxyAvailable(_ start: @escaping () -> Void) {
        guard proxyPreference && !proxyOnline else {
            start()
            return
        }
        guard jobs["proxy"] == nil else {
            message("代理还未就绪", "请等待当前连接或清理结束后再试。")
            return
        }
        afterProxyReady = start
        run("proxy")
    }

    func afterProxyStopped(_ finished: @escaping () -> Void) {
        guard jobs["proxy"] != nil else {
            finished()
            return
        }
        afterProxyReady = nil
        afterProxyUnavailable = nil
        afterProxyClose = finished
        disconnect("proxy")
    }

    func proxyStarted() {
        let callback = afterProxyReady
        afterProxyReady = nil
        afterProxyUnavailable = nil
        if !menuVisible { rebuild() }
        callback?()
        if callback == nil && !preferences.bool(forKey: "serverTip") {
            preferences.set(true, forKey: "serverTip")
            message("代理通道已就绪", "请从顶栏打开远程工程。已有窗口可能保留旧环境，请先保存工作再重连，在「诊断 VS Code 与代理」中核对。")
        }
    }
}
