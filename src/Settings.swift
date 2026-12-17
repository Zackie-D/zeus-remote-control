import AppKit

final class HostEditor: NSView {
    let name = NSTextField()
    let kind = NSSegmentedControl(
        labels: ["Ubuntu 桌面", "Linux 服务器"], trackingMode: .selectOne, target: nil, action: nil)
    let address = NSTextField()
    let port = NSTextField()
    let user = NSTextField()
    let auth = NSSegmentedControl(
        labels: ["SSH 密钥", "密码"], trackingMode: .selectOne, target: nil, action: nil)
    let key = NSTextField()
    let picker = NSButton(title: "选择…", target: nil, action: nil)
    let proxy = NSTextField()
    let useProxy = NSButton(checkboxWithTitle: "自动供 VS Code 和 Codex 使用", target: nil, action: nil)
    let hint = NSTextField(wrappingLabelWithString: "")
    let original: Host

    init(_ host: Host) {
        original = host
        super.init(frame: NSRect(x: 0, y: 0, width: 418, height: 299))
        func field(_ label: String, _ control: NSControl, y: CGFloat, width: CGFloat = 321) {
            let title = NSTextField(labelWithString: label)
            title.frame = NSRect(x: 0, y: y + 3, width: 82, height: 20)
            title.textColor = .secondaryLabelColor
            addSubview(title)
            control.frame = NSRect(x: 89, y: y, width: width, height: 24)
            addSubview(control)
        }
        kind.selectedSegment = host.desktop ? 0 : 1
        kind.segmentDistribution = .fillEqually
        auth.segmentDistribution = .fillEqually
        auth.selectedSegment = host.password ? 1 : 0
        auth.target = self
        auth.action = #selector(update)
        field("主机类型", kind, y: 270)
        field("显示名称", name, y: 234)
        name.placeholderString = "例如  机器人工作站"
        field("IP 或域名", address, y: 200, width: 241)
        address.placeholderString = "IP 或域名"
        port.frame = NSRect(x: 338, y: 200, width: 72, height: 24)
        port.placeholderString = "端口"
        port.toolTip = "SSH 端口"
        port.setAccessibilityLabel("SSH 端口")
        addSubview(port)
        field("登录用户", user, y: 166)
        user.placeholderString = "Ubuntu 用户名"
        field("认证方式", auth, y: 128)
        field("密钥文件", key, y: 94, width: 242)
        key.placeholderString = "留空使用 SSH Agent 或默认密钥"
        picker.frame = NSRect(x: 335, y: 91, width: 78, height: 30)
        picker.target = self
        picker.action = #selector(selectKey)
        addSubview(picker)
        field("Mac 代理", proxy, y: 60, width: 87)
        useProxy.frame = NSRect(x: 184, y: 59, width: 232, height: 24)
        useProxy.font = .systemFont(ofSize: 12)
        useProxy.toolTip = "只对可信主机启用，远端本机的其他进程也可能使用该通道。"
        useProxy.state = host.proxyEnabled == true ? .on : .off
        addSubview(useProxy)
        hint.font = .systemFont(ofSize: 12)
        hint.textColor = .secondaryLabelColor
        hint.frame = NSRect(x: 0, y: 2, width: 414, height: 46)
        addSubview(hint)
        name.stringValue = host.name
        address.stringValue = host.address
        user.stringValue = host.user
        port.stringValue = String(host.port)
        proxy.stringValue = String(host.proxyPort)
        key.stringValue = host.key
        update()
    }
    required init?(coder: NSCoder) { nil }

    @objc func update() {
        let password = auth.selectedSegment == 1
        key.isEnabled = !password
        picker.isEnabled = !password
        hint.stringValue =
            password
            ? "连接时由 OpenSSH 询问密码，Zeus 不保存密码。请在首次连接时核对主机指纹。"
            : "服务器应已登记对应的公钥。可选私钥，或选择已加载到 SSH Agent 的公钥文件。私钥留在 Mac。"
    }

    @objc func selectKey() {
        let panel = NSOpenPanel()
        panel.canChooseDirectories = false
        panel.showsHiddenFiles = true
        panel.directoryURL = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent(".ssh")
        if panel.runModal() == .OK, let url = panel.url { key.stringValue = url.path }
    }
    func value() throws -> Host {
        func trim(_ field: NSTextField) -> String {
            field.stringValue.trimmingCharacters(in: .whitespacesAndNewlines)
        }
        var h = original
        h.address = trim(address)
        h.user = trim(user)
        h.name = trim(name).isEmpty ? h.address : trim(name)
        h.desktop = kind.selectedSegment == 0
        h.password = auth.selectedSegment == 1
        h.key = h.password ? "" : (trim(key) as NSString).expandingTildeInPath
        if !h.key.isEmpty && !FileManager.default.isReadableFile(atPath: h.key) {
            throw SetupError("无法读取密钥文件，请重新选择。")
        }
        h.port = Int(trim(port)) ?? 0
        h.proxyPort = Int(trim(proxy)) ?? 0
        h.proxyEnabled = useProxy.state == .on ? true : (original.proxyEnabled == nil ? nil : false)
        try h.validate()
        if !h.sameDestination(as: original) { h.id = Host().id }
        return h
    }
}

extension Zeus {
    var active: Host? { profiles.active }
    var compressionFlag: URL? { active.map { store.state($0).appendingPathComponent("ssh-compression") } }
    var compressionEnabled: Bool {
        guard let file = compressionFlag else { return false }
        return (try? Data(contentsOf: file)) == Data("1".utf8)
    }
    func toggleCompression() {
        guard let file = compressionFlag else { return }
        let enable = !compressionEnabled
        do {
            try store.write(Data((enable ? "1" : "0").utf8), file)
            message(enable ? "已启用 SSH 传输压缩" : "已停用 SSH 传输压缩", "只影响当前主机的新 SSH 连接。请在工作保存后断开当前连接，再从 Zeus 打开工作区。")
        } catch {
            message("压缩设置未保存", error.localizedDescription)
        }
    }
    var busy: Bool {
        installing || jobs.keys.contains(where: { !["overview", "disconnect", "proxy"].contains($0) })
    }

    func hostMenu() -> NSMenu {
        let menu = NSMenu(title: "主机")
        menu.autoenablesItems = false
        for host in profiles.hosts {
            let item = add(
                menu, host.name, host.desktop ? "desktopcomputer" : "server.rack", "select/" + host.id)
            item.state = active?.id == host.id ? .on : .off
            item.toolTip = host.endpoint
        }
        if active != nil { menu.addItem(.separator()) }
        add(menu, "添加主机…", "plus", "addHost")
        if active != nil {
            add(menu, "编辑当前主机…", "slider.horizontal.3", "editHost")
            add(menu, "复制 SSH 别名", "doc.on.doc", "copyAlias")
            add(menu, "移除当前主机…", "minus.circle", "removeHost")
        }
        return menu
    }

    func editHost(_ old: Host?) {
        guard canChange() else { return }
        let form = HostEditor(old ?? Host())
        while true {
            let response = ask(
                old == nil ? "添加远程主机" : "主机设置", "保存时将独立的 Zeus 主机列表引入 ~/.ssh/config。已有配置会保留。",
                ["保存并连接", "仅保存", "取消"], view: form)
            guard response == 0 || response == 1 else { return }
            do {
                let h = try form.value()
                if h.proxyEnabled == true
                    && (old?.proxyEnabled != true || old?.id != h.id || old?.proxyPort != h.proxyPort)
                {
                    guard
                        ask(
                            "允许远端使用 Mac 代理？",
                            "只在可信主机上启用。\(h.endpoint) 上的其他本机进程也可能使用此通道。将为当前 SSH 会话临时配置代理，断开时清理。", ["取消", "允许"])
                            == 1
                    else { continue }
                }
                var list = profiles
                if list.hosts.contains(where: { $0.name == h.name && $0.id != old?.id }) {
                    throw SetupError("显示名称已使用，请换一个名称。")
                }
                if let old, let i = list.hosts.firstIndex(of: old) {
                    if old.id != h.id && ask("目标地址已变化", "将建立新的主机标识，原主机的同步基线和备份会单独保留。", ["取消", "继续"]) != 1 {
                        return
                    }
                    list.hosts[i] = h
                } else {
                    list.hosts.append(h)
                }
                list.selected = h.id
                try activate(list, connect: response == 0)
                return
            } catch { message("没有保存", error.localizedDescription) }
        }
    }

    func canChange() -> Bool {
        guard !busy && jobs["disconnect"] == nil && (jobs["proxy"] == nil || proxyOnline) else {
            message("当前主机仍有任务", "请先从菜单断开桌面、演示和代理，或等待配置及同步完成。")
            return false
        }
        return true
    }

    func activate(_ list: HostList, connect: Bool) throws {
        if jobs["proxy"] != nil {
            afterProxyStopped { [weak self] in
                do { try self?.activate(list, connect: connect) } catch {
                    self?.message("主机变更未保存", error.localizedDescription)
                }
            }
            return
        }
        let old = active
        if let old,
            old.id != list.active?.id || old.password != list.active?.password || old.key != list.active?.key
        {
            releaseMaster(old)
        }
        try store.save(list)
        profiles = list
        snapshot = nil
        lastList = []
        jobs.removeValue(forKey: "overview")?.disconnect()
        paused = !connect
        header.host.stringValue = active?.name ?? "Zeus Remote"
        header.refresh(nil, pending: connect)
        if !connect {
            header.state.stringValue = active == nil ? "开始" : "待连接"
            header.details.stringValue = active?.endpoint ?? "添加一台 Ubuntu 或 Linux 主机"
        }
        rebuild()
        if connect && active != nil { run("connect") }
    }

    func changeHost(_ target: String?) {
        guard canChange() else { return }
        var list = profiles
        if let id = target {
            guard list.hosts.contains(where: { $0.id == id }) else { return }
            if id == active?.id {
                run("connect")
                return
            }
            list.selected = id
        } else {
            guard let host = active,
                ask("移除 \(host.name)？", "只移除本机的主机记录和 SSH 别名。两端工程、密钥、快照及同步历史都会保留。", ["取消", "移除"]) == 1
            else { return }
            list.hosts.removeAll(where: { $0.id == host.id })
            list.selected = list.hosts.first?.id
        }
        do { try activate(list, connect: target != nil) } catch {
            message("主机变更未保存", error.localizedDescription)
        }
    }

    func releaseMaster(_ host: Host) {
        let p = Process()
        p.executableURL = URL(fileURLWithPath: "/usr/bin/ssh")
        // Use the original socket explicitly so edited hosts cannot receive this command.
        p.arguments = [
            "-F", "/dev/null", "-S", store.ssh.appendingPathComponent("zrc-" + host.id).path, "-O", "stop",
            host.alias,
        ]
        p.standardOutput = FileHandle.nullDevice
        p.standardError = FileHandle.nullDevice
        try? p.run()
    }

    func stopSession() {
        if installing
            || ["code", "sync", "repos", "moonlight", "connect", "check"].contains(where: { jobs[$0] != nil })
        {
            message("请先结束正在运行的操作", "串流可按 Control + Option + Shift + Q 退出，配置与同步请等待完成。")
            return
        }
        if (busy || jobs["proxy"] != nil)
            && ask("断开当前主机？", "本次共享、代理和演示将结束。VS Code、iTerm2 及远程桌面进程由你单独关闭。", ["取消", "断开"]) != 1
        {
            return
        }
        paused = true
        for k in ["native", "display", "mujoco"] { disconnect(k) }
        jobs.removeValue(forKey: "overview")?.disconnect()
        snapshot = nil
        header.refresh(nil, pending: false)
        header.details.stringValue = active?.endpoint ?? "请选择主机"
        afterProxyStopped { [weak self] in self?.run("disconnect") }
    }
}
