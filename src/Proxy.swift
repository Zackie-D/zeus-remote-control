import AppKit

extension Zeus {
    var proxyOnline: Bool {
        guard let job = jobs["proxy"] else { return false }
        return job.ready && !job.stopped && job.process.isRunning
    }
    var proxyPreference: Bool { active?.proxyEnabled == true }

    func addProxyItems() {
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
            enabled: !installing && jobs["code"] == nil && jobs["sync"] == nil
                && (jobs["proxy"] == nil || proxyOnline))
        entry.state = proxyOnline ? .on : (jobs["proxy"] == nil ? .off : .mixed)
        entry.toolTip = proxyOnline ? "点按关闭并取消当前主机的自动代理" : "仅在受信任的主机上为 VS Code、Codex 和远端工具启用"
        add(
            menu, jobs["diagnose"] == nil ? "诊断 VS Code 与代理…" : "正在检查远程网络…", "stethoscope", "diagnose",
            enabled: jobs["diagnose"] == nil && (jobs["proxy"] == nil || proxyOnline))
    }

    func toggleProxy() {
        guard let host = active, let i = profiles.hosts.firstIndex(of: host) else { return }
        let enable = jobs["proxy"] == nil
        if enable && !proxyPreference {
            let note =
                "将 \(host.endpoint) 的远端回环端口转发到 Mac 的 127.0.0.1:\(host.proxyPort)，在该 SSH 会话的启动环境中临时配置代理。远端其他本机进程也可能访问通道。启用后快速连接与环境配置会自动建立通道。"
            guard ask("信任这台主机使用 Mac 代理？", note, ["取消", "启用"]) == 1 else { return }
        }
        var next = profiles
        next.hosts[i].proxyEnabled = enable
        do {
            try store.save(next)
            profiles = next
        } catch {
            message("代理设置未保存", error.localizedDescription)
            return
        }
        if enable {
            run("proxy")
        } else {
            afterProxyClose = { [weak self] in
                self?.message("代理已关闭", "新会话已恢复原设置。正在运行的远程 VS Code 和 Codex 仍可能保留旧环境，请先保存工作，再重新连接。")
            }
            disconnect("proxy")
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
        afterProxyClose = finished
        disconnect("proxy")
    }

    func proxyStarted() {
        let callback = afterProxyReady
        afterProxyReady = nil
        if !menuVisible { rebuild() }
        callback?()
        if callback == nil && !preferences.bool(forKey: "serverTip") {
            preferences.set(true, forKey: "serverTip")
            message("代理通道已就绪", "新启动的远程 VS Code 和 Codex 可继承代理。已有进程需要重新连接。请先保存工作，在「诊断 VS Code 与代理」中核对进程状态。")
        }
    }
}
