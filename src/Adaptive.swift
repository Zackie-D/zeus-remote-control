import AppKit

extension Zeus {
    func optionFile(_ name: String) -> URL? {
        active.map { store.state($0).appendingPathComponent(name) }
    }

    var autoEnabled: Bool {
        guard let url = optionFile("adapt-disabled") else { return false }
        return !FileManager.default.fileExists(atPath: url.path)
    }

    var autoResult: [String: Any] {
        guard let url = optionFile("adaptation.json"), let data = try? Data(contentsOf: url),
            let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any]
        else { return [:] }
        return obj
    }

    var compressionMode: String {
        guard let url = optionFile("ssh-compression"),
            let flag = try? String(contentsOf: url, encoding: .utf8),
            ["1", "0"].contains(flag)
        else { return "auto" }
        return flag
    }

    var compressionEnabled: Bool {
        compressionMode == "1"
            || (compressionMode == "auto" && autoEnabled && autoResult["compression"] as? Bool == true)
    }

    func addAdaptiveItems(_ tools: NSMenu) {
        let submenu = NSMenu(title: "自动适配")
        submenu.autoenablesItems = false
        let d = autoResult
        let status: String
        if !autoEnabled {
            status = "已关闭"
        } else if jobs["autoForce"] != nil {
            status = "正在检测…"
        } else if d["notice"] != nil {
            status = "需要检查"
        } else if d["owned"] != nil {
            status = "本地盘缓存"
        } else if d["reason"] as? String == "custom" {
            status = "自定义路径"
        } else if d["system"] != nil {
            status = "原路径"
        } else {
            status = "待检测"
        }
        let idle = !busy && jobs["disconnect"] == nil && (jobs["proxy"] == nil || proxyOnline)
        add(tools, "自动适配 · " + status, "slider.horizontal.3").submenu = submenu
        add(submenu, "查看适配报告…", "doc.text.magnifyingglass", "autoReport", enabled: jobs["autoReport"] == nil)
        add(
            submenu, autoEnabled ? "重新检测并应用…" : "开启并检测…", "arrow.triangle.2.circlepath", "autoForce",
            enabled: idle)
        if autoEnabled {
            add(submenu, "关闭自动适配…", "power", "autoOff", enabled: idle)
        }
        let compression = add(tools, "SSH 传输压缩", "arrow.down.right.and.arrow.up.left", enabled: idle)
        compression.state = compressionEnabled ? .on : .off
        let modes = NSMenu(title: "SSH 传输压缩")
        modes.autoenablesItems = false
        for (mode, title) in [("auto", "跟随自动适配"), ("1", "始终开启"), ("0", "始终关闭")] {
            let row = add(modes, title, "", "compression/" + mode)
            row.state = compressionMode == mode ? .on : .off
        }
        modes.addItem(.separator())
        add(modes, "新建 SSH 连接时生效", "info.circle", enabled: false)
        compression.submenu = modes
    }

    func setCompression(_ value: String) {
        guard let file = optionFile("ssh-compression"), ["auto", "1", "0"].contains(value) else { return }
        do { try store.write(Data(value.utf8), file) } catch {
            message("压缩设置未保存", error.localizedDescription)
        }
    }

    // No password prompts, network diagnostics, or automatic restarts on opening the IDE.
    func scheduleVerification() {
        guard let id = active?.id, autoEnabled else { return }
        for seconds in [15, 60] {
            DispatchQueue.main.asyncAfter(deadline: .now() + .seconds(seconds)) { [weak self] in
                guard let self, !self.quitting, !self.paused, self.active?.id == id,
                    self.autoEnabled, let host = self.active
                else { return }
                let check = Job("verifyCode", host: host, store: self.store)
                check.process.environment?["ZEUS_ACTIVE_PROXY_PORT"] = String(
                    self.proxyOnline ? self.jobs["proxy"]?.proxyPort ?? 0 : 0)
                check.start(onReady: {}) { _, _ in }
            }
        }
    }
}
