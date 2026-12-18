import Foundation

struct SetupError: LocalizedError {
    var errorDescription: String?
    init(_ message: String) { errorDescription = message }
}

enum ProxyMode: String, Codable, CaseIterable {
    case off, ai, codex, claude, extensions, session

    var title: String {
        switch self {
        case .off: return "关闭"
        case .ai: return "仅 AI 插件"
        case .codex: return "仅 Codex"
        case .claude: return "仅 Claude Code"
        case .extensions: return "VS Code 扩展"
        case .session: return "开发会话"
        }
    }
    var details: String {
        switch self {
        case .off: return "不建立 Mac 代理通道。"
        case .ai: return "仅远端 Codex 与 Claude Code 插件的后台程序使用代理。"
        case .codex: return "只给远端 Codex 插件的后台程序设置代理。"
        case .claude: return "只给远端 Claude Code 插件的后台程序设置代理。"
        case .extensions: return "AI 插件和遵循 VS Code HTTP 设置的远端扩展使用代理。普通终端不注入代理。"
        case .session: return "同一 SSH 连接的终端、远程开发工具和插件都会继承代理变量。"
        }
    }
}

struct Host: Codable, Equatable {
    var id = String(UUID().uuidString.prefix(13)).lowercased().replacingOccurrences(of: "-", with: "")
    var name = ""
    var address = ""
    var port = 22
    var user = ""
    var desktop = true
    var password = false
    var key = ""
    var proxyPort = 7897
    var proxyEnabled: Bool? = nil
    // Existing trusted hosts narrow to AI on upgrade. Never grant trust to new hosts.
    var proxyMode: ProxyMode? = nil
    var preferredRoute: ProxyMode { proxyMode.flatMap { $0 == .off ? nil : $0 } ?? .ai }
    var route: ProxyMode { proxyEnabled == true ? preferredRoute : .off }
    // Name is public to OpenSSH and Remote-SSH. Only the stable ID owns state.
    var strictChecking: Bool? = nil
    var keepAliveInterval: Int? = nil
    var keepAliveCount: Int? = nil
    var alias: String { name }

    static func validName(_ value: String) -> Bool {
        value.range(of: #"\A[A-Za-z0-9][A-Za-z0-9_.-]{0,62}\z"#, options: .regularExpression) != nil
    }
    var endpoint: String { user + "@" + (address.contains(":") ? "[\(address)]" : address) + ":\(port)" }

    func validate() throws {
        func matches(_ text: String, _ pattern: String) -> Bool {
            text.range(of: pattern, options: .regularExpression) != nil
                && !text.contains(where: { $0.isNewline })
        }
        guard matches(id, "^[0-9a-f]{12}$") else { throw SetupError("主机内部标识无效。") }
        guard Self.validName(name) else {
            throw SetupError("请填写 1 到 63 位 SSH Host，以英文字母或数字开头，可包含点、短横线和下划线。")
        }
        guard (1...86400).contains(keepAliveInterval ?? 25), (1...1000).contains(keepAliveCount ?? 3) else {
            throw SetupError("SSH 保活参数无效。")
        }
        guard
            matches(address, "^[a-zA-Z0-9][a-zA-Z0-9.-]{0,252}$")
                || (matches(address, "^[0-9a-fA-F:]{2,39}$") && address.contains(":"))
        else { throw SetupError("地址请填 IP 或主机名，端口单独填写。") }
        guard matches(user, "^[a-zA-Z0-9_][a-zA-Z0-9_.-]{0,63}$") else {
            throw SetupError("请使用远端的 Linux 用户名。")
        }
        guard (1...65535).contains(port), (1...65535).contains(proxyPort) else {
            throw SetupError("端口范围为 1 至 65535。")
        }
        if !password && !key.isEmpty {
            guard key.hasPrefix("/"), !key.contains(where: { $0.isNewline }),
                !key.unicodeScalars.contains(where: { CharacterSet.controlCharacters.contains($0) }),
                !key.contains(where: { "\"\\%$\r\n\t".contains($0) })
            else {
                throw SetupError("请选择本机密钥文件，路径不能包含引号、换行、美元或百分号。")
            }
        }
    }
    func sameDestination(as other: Host) -> Bool {
        address == other.address && port == other.port && user == other.user
    }
    var config: String {
        var lines = [
            "Host \(alias)", "HostName \(address)", "User \(user)", "Port \(port)",
            "StrictHostKeyChecking \(strictChecking == true ? "yes":"ask")",
            "ServerAliveInterval \(keepAliveInterval ?? 25)", "ServerAliveCountMax \(keepAliveCount ?? 3)",
            "ConnectTimeout 10", "ControlMaster auto", "ControlPath ~/.ssh/zrc-\(id)",
            "ControlPersist 15m", "ForwardAgent no", "ForwardX11 no",
        ]
        if keepAliveInterval != nil { lines.append("TCPKeepAlive yes") }
        if password {
            lines += [
                "PubkeyAuthentication no", "PreferredAuthentications keyboard-interactive,password",
                "PasswordAuthentication yes", "KbdInteractiveAuthentication yes",
            ]
        } else {
            lines += ["PreferredAuthentications publickey", "PubkeyAuthentication yes"]
            if !key.isEmpty { lines += ["IdentityFile \"\(key)\"", "IdentitiesOnly yes"] }
        }
        return lines.joined(separator: "\n    ") + "\n"
    }
}

struct HostList: Codable {
    var hosts = [Host]()
    var selected: String?
    var sshFormat: Int? = nil
    var active: Host? { hosts.first(where: { $0.id == selected }) ?? hosts.first }
}

struct HostStore {
    let home: URL
    var root: URL { home.appendingPathComponent("Library/Application Support/Zeus Remote") }
    var ssh: URL { home.appendingPathComponent(".ssh") }
    var config: URL { ssh.appendingPathComponent("config") }
    private let start = "# >>> Zeus Remote >>>\n"
    private let end = "# <<< Zeus Remote <<<\n"
    private var legacyFile: URL { ssh.appendingPathComponent("zeus-remote.conf") }
    var file: URL { root.appendingPathComponent("hosts.json") }
    let marker = "# Zeus Remote • managed SSH hosts\n"
    let include = "# Zeus Remote • managed include\nInclude ~/.ssh/zeus-remote.conf\n"
    let fm = FileManager.default

    func state(_ host: Host) -> URL { root.appendingPathComponent("hosts/" + host.id) }
    func privateDir(_ dir: URL) throws {
        try fm.createDirectory(
            at: dir, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
    }
    func write(_ data: Data, _ path: URL) throws {
        if (try? fm.destinationOfSymbolicLink(atPath: path.path)) != nil {
            throw SetupError("配置文件是符号链接，已保留。请检查 \(path.path)")
        }
        try data.write(to: path, options: .atomic)
        try fm.setAttributes([.posixPermissions: 0o600], ofItemAtPath: path.path)
    }
    private func read(_ url: URL) throws -> Data? {
        if (try? fm.destinationOfSymbolicLink(atPath: url.path)) != nil {
            throw SetupError("配置是符号链接，已保留。请检查 \(url.path)")
        }
        guard fm.fileExists(atPath: url.path) else { return nil }
        let attrs = try fm.attributesOfItem(atPath: url.path)
        guard attrs[.type] as? FileAttributeType == .typeRegular, attrs[.referenceCount] as? Int == 1 else {
            throw SetupError("配置不是独立的普通文件，已保留。")
        }
        return try Data(contentsOf: url)
    }

    private func text(_ data: Data?) throws -> String {
        guard let data else { return "" }
        guard let text = String(data: data, encoding: .utf8) else {
            throw SetupError("SSH 配置不是 UTF-8，未修改原文件。")
        }
        return text
    }

    private func validate(_ list: HostList) throws {
        for host in list.hosts { try host.validate() }
        guard Set(list.hosts.map(\.id)).count == list.hosts.count else { throw SetupError("主机标识重复") }
        guard Set(list.hosts.map { $0.alias.lowercased() }).count == list.hosts.count else {
            throw SetupError("SSH Host 重名。名称不区分大小写。")
        }
    }

    // Only literal aliases are conflicts. Keep wildcard defaults and other Includes intact.
    private func names(_ source: String) -> Set<String> {
        var result = Set<String>()
        for line in source.split(whereSeparator: \.isNewline) {
            let words = line.prefix(while: { $0 != "#" }).split { $0.isWhitespace || $0 == "=" }
            if words.first?.lowercased() == "host" {
                for word in words.dropFirst() {
                    result.insert(word.trimmingCharacters(in: CharacterSet(charactersIn: "\"'")).lowercased())
                }
            }
        }
        return result
    }

    private func block(_ list: HostList) -> String {
        guard !list.hosts.isEmpty else { return "" }
        // Restore global scope for directives at the start of the user's original file.
        return start + list.hosts.map(\.config).joined(separator: "\n") + "\nHost *\n" + end
    }

    private func split(_ source: String, previous: HostList?) throws -> (manual: String, legacy: Bool) {
        var rest = source
        let legacy = rest.hasPrefix(include)
        if previous?.sshFormat == 2, previous?.hosts.isEmpty == false, !rest.hasPrefix(start) {
            throw SetupError("没有找到 Zeus 主机区块。请检查 ~/.ssh/config，已停止自动连接和写入。")
        }
        if legacy {
            rest = String(rest.dropFirst(include.count))
        } else if rest.hasPrefix(start) {
            guard let previous, previous.sshFormat == 2, !previous.hosts.isEmpty,
                rest.hasPrefix(block(previous))
            else {
                throw SetupError("Zeus 管理的 SSH 配置已被手动修改，未覆盖。请核对 ~/.ssh/config 的 Zeus 区块。")
            }
            rest = String(rest.dropFirst(block(previous).count))
        }
        if rest.contains(start.trimmingCharacters(in: .newlines))
            || rest.contains(end.trimmingCharacters(in: .newlines))
            || rest.range(
                of: #"(?im)^\h*Include(?:\h|=)[^\r\n#]*zeus-remote\.conf\b"#, options: .regularExpression)
                != nil
        {
            throw SetupError("SSH 配置中有重复区块或自定义 Zeus 引用，已保留原文件。")
        }
        return (rest, legacy)
    }

    func load() throws -> HostList {
        guard let bytes = try read(file) else { return HostList() }
        var list = try JSONDecoder().decode(HostList.self, from: bytes)
        let source = try text(read(config))
        guard list.sshFormat == nil || list.sshFormat == 2 else { throw SetupError("主机列表来自更新版本，请先升级 Zeus。") }
        if list.sshFormat == nil {
            // Older display names allowed spaces and duplicate aliases in the main SSH file.
            var taken = names(try split(source, previous: list).manual)
            for i in list.hosts.indices {
                let host = list.hosts[i]
                let base = Host.validName(host.name) ? host.name : (host.desktop ? "ubuntu" : "server")
                var candidate = base
                var index = 2
                while taken.contains(candidate.lowercased()) {
                    let suffix = "-\(index)"
                    candidate = String(base.prefix(63 - suffix.count)) + suffix
                    index += 1
                }
                list.hosts[i].name = candidate
                taken.insert(candidate.lowercased())
            }
            list.sshFormat = 2
            try save(list)
        } else {
            try validate(list)
            let parts = try split(source, previous: list)
            try checkNames(list, in: parts.manual)
        }
        return list
    }

    private func checkNames(_ list: HostList, in source: String) throws {
        let existing = names(source)
        if let clash = list.hosts.first(where: { existing.contains($0.alias.lowercased()) }) {
            throw SetupError("~/.ssh/config 已有 Host \(clash.alias)，请选择其他 Host 名称。")
        }
    }

    func save(_ value: HostList, validateOnly: Bool = false) throws {
        var list = value
        list.sshFormat = 2
        try validate(list)
        let previousData = try read(file)
        let previous = try previousData.map { try JSONDecoder().decode(HostList.self, from: $0) }
        if let format = previous?.sshFormat, format != 2 {
            throw SetupError("主机列表来自更新版本，请先升级 Zeus。")
        }
        let original = try read(config)
        let old = try text(original)
        let parts = try split(old, previous: previous)
        try checkNames(list, in: parts.manual)
        let updated = block(list) + parts.manual
        var archive: Data?
        if parts.legacy {
            if let data = try read(legacyFile) {
                let legacyHosts = (previous?.hosts ?? []).map { host -> String in
                    var copy = host
                    copy.name = "zeus-" + host.id
                    return copy.config
                }
                let expected = marker + legacyHosts.joined(separator: "\n") + "\nHost *\n"
                guard data == Data(expected.utf8) else {
                    throw SetupError("旧版 SSH 片段有自定义改动，已停止迁移并保留原文件。")
                }
                archive = data
            }
        }
        if validateOnly { return }
        try privateDir(ssh)
        try privateDir(root)
        for host in list.hosts {
            let dir = state(host)
            for sub in ["plans", "bases"] { try privateDir(dir.appendingPathComponent(sub)) }
            let registry = dir.appendingPathComponent("projects.json")
            if !fm.fileExists(atPath: registry.path) { try write(Data("{}".utf8), registry) }
        }
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.prettyPrinted, .sortedKeys]
        let bytes = try encoder.encode(list)
        let next = Data(updated.utf8)
        let change = old != updated
        if change, let original {
            let backup = root.appendingPathComponent("ssh-backup-" + UUID().uuidString)
            try privateDir(backup)
            try write(original, backup.appendingPathComponent("config"))
            if let archive { try write(archive, backup.appendingPathComponent("zeus-remote.conf")) }
            if let previousData { try write(previousData, backup.appendingPathComponent("hosts.json")) }
        }
        guard try read(config) == original, try read(file) == previousData else {
            throw SetupError("配置在保存期间发生变化，请重试。")
        }
        do {
            if change { try write(next, config) }
            if bytes != previousData { try write(bytes, file) }
        } catch {
            if change, (try? read(config)) == next {
                if let original { try? write(original, config) } else { try? fm.removeItem(at: config) }
            }
            if (try? read(file)) == bytes {
                if let previousData { try? write(previousData, file) } else { try? fm.removeItem(at: file) }
            }
            throw error
        }
        if let archive, (try? read(legacyFile)) == archive { try? fm.removeItem(at: legacyFile) }
    }
}
