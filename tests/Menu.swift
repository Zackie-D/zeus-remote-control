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
            let desktop = Host(name: "test-workstation", address: "192.0.2.12", port: 2222, user: "dev")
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
            editor.name.stringValue = ""
            precondition((try? editor.value()) == nil)
            editor.name.stringValue = "Lab-GPU"
            let cloud = try editor.value()
            precondition(!cloud.desktop && cloud.password && cloud.id != desktop.id)
            precondition(cloud.proxyEnabled != true)
            let list = HostList(hosts: [trusted, cloud], selected: desktop.id)
            try activate(list, connect: false)
            let launch = Job("overview", host: trusted, store: store).process.environment
            precondition(launch?["ZEUS_PROXY_MODE"] == "ai")
            precondition(launch?["ZEUS_HOST"] == trusted.name)
            precondition(launch?["ZEUS_HOST_ID"] == trusted.id)
            precondition(launch?["ZEUS_SSH_CONFIG"] == store.config.path)
            precondition(proxyPreference)
            precondition(!compressionEnabled)
            precondition(autoEnabled && compressionMode == "auto")
            let options = menu.item(withTitle: "工具与设置")?.submenu
            precondition(options?.item(withTitle: "自动适配 · 待检测")?.submenu?.numberOfItems == 3)
            precondition(
                options?.item(withTitle: "SSH 传输压缩")?.submenu?.item(withTitle: "跟随自动适配")?.state == .on)
            setCompression("1")
            rebuild()
            precondition(compressionEnabled)
            precondition(menu.item(withTitle: "工具与设置")?.submenu?.item(withTitle: "SSH 传输压缩")?.state == .on)
            let routes = menu.item(withTitle: "代理模式 · 仅 AI 插件")?.submenu
            precondition(routes?.item(withTitle: "仅 AI 插件")?.state == .on)
            precondition(routes?.item(withTitle: "开发会话")?.state == .off)
            precondition(routes?.item(withTitle: "自定义 AI 插件")?.submenu?.numberOfItems == 2)
            precondition(menu.item(withTitle: "重新连接 Mac 代理") != nil)
            precondition(menu.item(withTitle: "诊断 VS Code 与代理…") != nil)
            precondition(menu.item(withTitle: "Ubuntu 原生桌面") != nil)
            precondition(menu.item(withTitle: "切换主机")?.submenu?.items.first?.state == .on)
            precondition(menu.item(withTitle: "工具与设置")?.submenu?.item(withTitle: "无屏备用桌面 · Xfce") != nil)
            let pathFile = store.state(trusted).appendingPathComponent("workspace-path")
            let workspace = "/srv/测试 workspace"
            try store.write(Data(workspace.utf8), pathFile)
            rebuild()
            precondition(
                menu.item(withTitle: "VS Code 打开 · " + workspace)?.representedObject as? String == "code")
            precondition(menu.item(withTitle: "更改工作区路径…")?.representedObject as? String == "path")
            let reg = registry
            try store.write(Data("{\"Demo\":\"Demo\"}".utf8), reg)
            precondition(syncMenu().item(withTitle: "Demo")?.submenu?.numberOfItems == 3)
            precondition(syncMenu().item(withTitle: "绑定已有工程…") != nil)
            lastList = ["Demo"]
            try activate(HostList(hosts: list.hosts, selected: cloud.id), connect: false)
            precondition(!proxyPreference && !compressionEnabled)
            precondition(menu.item(withTitle: "工具与设置")?.submenu?.item(withTitle: "SSH 传输压缩")?.state == .off)
            precondition(menu.item(withTitle: "代理模式 · 关闭")?.submenu?.item(withTitle: "关闭")?.state == .on)
            precondition(menu.item(withTitle: "保持 Mac 代理通道") != nil)
            precondition(menu.item(withTitle: "Ubuntu 原生桌面") == nil)
            precondition(menu.item(withTitle: "SSH + VS Code 打开工作区")?.isEnabled == true)
            precondition(menu.item(withTitle: "VS Code 打开远程路径…")?.isEnabled == true)
            precondition(menu.item(withTitle: "更改工作区路径…") == nil)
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
        verifyJobs()
    }

    func verifyJobs() {
        DispatchQueue.main.asyncAfter(deadline: .now() + 8) {
            fputs("FAIL proxy lifecycle timeout\n", stderr)
            exit(1)
        }
        let job = Job("proxy", host: active!, store: store)
        // A background SSH master may still have a copy of stdout.
        job.testProgram = """
            import subprocess
            subprocess.Popen(['/bin/sleep','4'], stdin=subprocess.DEVNULL)
            print('ZEUS_PORT=17898')
            print('ZEUS_READY')
            """
        let started = ProcessInfo.processInfo.systemUptime
        job.start { ok, _ in
            guard ok, job.ready, job.proxyPort == 17898, ProcessInfo.processInfo.systemUptime - started < 2
            else {
                fputs("FAIL finished process still waiting on inherited pipe\n", stderr)
                exit(1)
            }
            print("PASS direct process exit with inherited pipe")
            self.verifyProxyTimeout()
        }
    }

    func verifyProxyTimeout() {
        let job = Job("proxy", host: active!, store: store)
        job.testProgram = """
            import signal, time
            signal.signal(signal.SIGTERM, signal.SIG_IGN)
            print('ZEUS_READY',flush=True)
            time.sleep(15)
            """
        let started = ProcessInfo.processInfo.systemUptime
        job.start(onReady: {
            job.disconnect(grace: 0.1, forceAfter: 0.4)
            job.disconnect()
        }) { ok, text in
            precondition(!ok && job.timedOut && job.stopped && !job.process.isRunning && !text.isEmpty)
            precondition(ProcessInfo.processInfo.systemUptime - started < 2)
            print("PASS hung proxy ignores EOF and TERM, deadline ends only the owned process")
            self.verifyQuit()
        }
    }

    func verifyQuit() {
        let env = ProcessInfo.processInfo.environment
        let cleaning = env["ZEUS_QUIT_TEST"] == "cleaning"
        testProxy = """
            import os, sys, time
            from pathlib import Path
            print('ZEUS_PORT=17897',flush=True)
            print('ZEUS_READY',flush=True)
            sys.stdin.read()
            time.sleep(1.5)
            Path(os.environ['ZEUS_QUIT_DIR'], 'restored').touch()
            """
        afterProxyReady = { [self] in
            precondition(proxyOnline)
            if cleaning { jobs["proxy"]?.disconnect() }
            rebuild()
            precondition(menu.item(withTitle: "退出 Zeus")?.isEnabled == true)
            precondition(menu.item(withTitle: "强制退出 Zeus…") == nil)
            afterProxyClose = { fatalError("quit must cancel queued actions") }
            let stamp = URL(fileURLWithPath: env["ZEUS_QUIT_DIR"]!).appendingPathComponent("start")
            try! String(Date().timeIntervalSince1970).write(to: stamp, atomically: true, encoding: .utf8)
            if cleaning {
                NSApp.terminate(nil)
            } else {
                choose("quit")
            }
        }
        run("proxy")
    }
}
