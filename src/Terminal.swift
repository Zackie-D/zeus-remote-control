import AppKit

extension Zeus {
    func terminalThroughProxyIfNeeded(_ action: String) {
        if active?.route == .session {
            whenProxyAvailable { [weak self] in self?.terminal(action) }
        } else {
            terminal(action)
        }
    }

    func terminal(_ action: String) {
        guard let host = active else { return }
        let ws = NSWorkspace.shared
        let terminal =
            ws.urlForApplication(withBundleIdentifier: "com.googlecode.iterm2")
            ?? ws.urlForApplication(withBundleIdentifier: "com.apple.Terminal")
        guard let terminal else {
            message("无法打开终端", "请检查 iTerm2 或系统终端。")
            return
        }
        let track = action != "shell"
        if track && busy {
            message("仍有任务运行", "请先结束其他任务。")
            return
        }
        do {
            let dir = store.root.appendingPathComponent("sessions")
            try store.privateDir(dir)
            let nonce = UUID().uuidString
            let command = dir.appendingPathComponent(nonce + ".command")
            let status = dir.appendingPathComponent(nonce + ".result")
            func q(_ path: String) -> String { "'" + path.replacingOccurrences(of: "'", with: "'\\''") + "'" }
            let script = """
                #!/bin/zsh -f
                umask 077
                export ZEUS_HOST=\(q(host.alias)) ZEUS_HOST_ID=\(q(host.id)) ZEUS_SSH_CONFIG=\(q(store.config.path))
                export ZEUS_PROXY_MODE=\(q(host.route.rawValue))
                export ZEUS_CODE=\(q(codePath))
                export PYTHONDONTWRITEBYTECODE=1
                cd "$HOME"
                /usr/bin/python3 -I -B \(q(assets.appendingPathComponent("driver.py").path)) terminal \(q(action)) \(host.desktop ? "desktop" : "server")
                result=$?
                if [[ \(track ? "yes":"no") == yes ]]; then
                  print -r -- "$result" > \(q(status.path))
                fi
                /bin/rm -f -- "$0"
                if (( result != 0 )); then read -r "answer?操作未完成。按回车关闭。"; fi
                exit $result
                """
            try store.write(Data(script.utf8), command)
            try FileManager.default.setAttributes([.posixPermissions: 0o700], ofItemAtPath: command.path)
            if track {
                installing = true
                waitingFor = status
            }
            ws.open([command], withApplicationAt: terminal, configuration: NSWorkspace.OpenConfiguration()) {
                _, error in
                DispatchQueue.main.async {
                    if let error {
                        if track { self.installing = false }
                        self.message("无法打开终端", error.localizedDescription)
                    } else if track {
                        self.awaitTerminal(status, action: action, deadline: Date().addingTimeInterval(3600))
                    }
                }
            }
        } catch { message("终端启动失败", error.localizedDescription) }
    }

    func awaitTerminal(_ path: URL, action: String, deadline: Date) {
        guard waitingFor == path && installing && !quitting else { return }
        if let result = try? String(contentsOf: path, encoding: .utf8), !result.isEmpty {
            try? FileManager.default.removeItem(at: path)
            installing = false
            if result.trimmingCharacters(in: .whitespacesAndNewlines) == "0" {
                paused = false
                if action == "bootstrap" { scheduleVerification() }
                refresh(force: true)
                if action == "bootstrap", active?.desktop == true {
                    choose("native")
                } else {
                    message(
                        "操作完成", action == "bootstrap" ? "已配置 SSH 和开发工具，并请求打开 VS Code 远程工作区。" : "请在终端查看运行结果。")
                }
            } else {
                message("终端任务未完成", "请查看终端输出。已经安装的组件会在下次配置时复用。")
            }
            return
        }
        if Date() > deadline {
            installing = false
            message("已停止等待", "请在终端核对配置结果。")
            return
        }
        DispatchQueue.main.asyncAfter(deadline: .now() + 1) { [weak self] in
            self?.awaitTerminal(path, action: action, deadline: deadline)
        }
    }

    func prepareHost() {
        guard let host = active else { return }
        let details =
            host.desktop
            ? "补齐 Git、Zsh、终端和 TigerVNC 组件，配置 VS Code 后连接已登录的 GNOME X11 桌面。共享时实体屏幕也能看到操作。"
            : "补齐 Git、Zsh、Python 和 tmux，配置 VS Code 并打开工作区。其他 Linux 系统可直接选择「SSH + VS Code」。"
        if ask(
            "配置 \(host.name) 的 Ubuntu 环境？",
            host.endpoint + "\n\n" + details
                + "\n\n在终端通过 apt 安装缺少的软件包，并按需从 GitHub 获取 Oh My Zsh。不会更换系统 Shell、重启主机或覆盖 .zshrc。",
            ["取消", "开始配置"]) == 1
        {
            whenProxyAvailable { [weak self] in self?.terminal("bootstrap") }
        }
    }
}
