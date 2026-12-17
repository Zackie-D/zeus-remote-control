import Foundation

struct SetupError: LocalizedError {
    var errorDescription: String?
    init(_ message: String) { errorDescription = message }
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
    var alias: String { "zeus-" + id }
    var endpoint: String { user + "@" + (address.contains(":") ? "[\(address)]" : address) + ":\(port)" }

    func validate() throws {
        func matches(_ text: String, _ pattern: String) -> Bool {
            text.range(of: pattern, options: .regularExpression) != nil
                && !text.contains(where: { $0.isNewline })
        }
        guard matches(id, "^[0-9a-f]{12}$"), !name.isEmpty, name.count <= 40,
            !name.contains(where: { $0.isNewline })
        else { throw SetupError("请填写 1 到 40 个字的主机名称。") }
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
            "StrictHostKeyChecking ask", "ServerAliveInterval 25", "ServerAliveCountMax 3",
            "ConnectTimeout 10", "ControlMaster auto", "ControlPath ~/.ssh/zrc-\(id)",
            "ControlPersist 15m", "ForwardAgent no", "ForwardX11 no",
        ]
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
    var active: Host? { hosts.first(where: { $0.id == selected }) ?? hosts.first }
}

struct HostStore {
    let home: URL
    var root: URL { home.appendingPathComponent("Library/Application Support/Zeus Remote") }
    var ssh: URL { home.appendingPathComponent(".ssh") }
    var managed: URL { ssh.appendingPathComponent("zeus-remote.conf") }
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
    func load() throws -> HostList {
        guard fm.fileExists(atPath: file.path) else { return HostList() }
        let value = try JSONDecoder().decode(HostList.self, from: Data(contentsOf: file))
        for host in value.hosts { try host.validate() }
        return value
    }
    func save(_ list: HostList) throws {
        for host in list.hosts { try host.validate() }
        guard Set(list.hosts.map(\.id)).count == list.hosts.count else { throw SetupError("主机标识重复") }
        try privateDir(ssh)
        try privateDir(root)
        let config = ssh.appendingPathComponent("config")
        let old = try fm.fileExists(atPath: config.path) ? String(contentsOf: config, encoding: .utf8) : ""
        let previous =
            try fm.fileExists(atPath: managed.path) ? String(contentsOf: managed, encoding: .utf8) : ""
        if !previous.isEmpty && !previous.hasPrefix(marker) {
            throw SetupError("已有非 Zeus 管理的 zeus-remote.conf，已停止写入。")
        }
        var updated = old
        if !list.hosts.isEmpty && !old.hasPrefix(include) {
            if old.contains("~/.ssh/zeus-remote.conf") { throw SetupError("SSH 配置已有自定义 Zeus 引用，请先核对文件开头。") }
            if !old.isEmpty {
                try write(Data(old.utf8), root.appendingPathComponent("ssh-config-\(UUID().uuidString).bak"))
            }
            updated = include + old
        } else if list.hosts.isEmpty && old.hasPrefix(include) {
            updated = String(old.dropFirst(include.count))
        }
        for host in list.hosts {
            let dir = state(host)
            for sub in ["plans", "bases"] { try privateDir(dir.appendingPathComponent(sub)) }
            let registry = dir.appendingPathComponent("projects.json")
            if !fm.fileExists(atPath: registry.path) { try write(Data("{}".utf8), registry) }
        }
        let block = marker + list.hosts.map(\.config).joined(separator: "\n") + "\nHost *\n"
        do {
            try write(Data(block.utf8), managed)
            if old != updated { try write(Data(updated.utf8), config) }
            let enc = JSONEncoder()
            enc.outputFormatting = [.prettyPrinted, .sortedKeys]
            try write(try enc.encode(list), file)
        } catch {
            if !previous.isEmpty { try? write(Data(previous.utf8), managed) }
            if old != updated { try? write(Data(old.utf8), config) }
            throw error
        }
    }
}
