import Foundation

@main struct ProfileTests {
    static func main() throws {
        let fm = FileManager.default
        let home = fm.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        defer { try? fm.removeItem(at: home) }
        let store = HostStore(home: home)
        try store.privateDir(store.ssh)
        let config = store.ssh.appendingPathComponent("config")
        let original = "Host personal\n  HostName personal.invalid\n# keep this\n"
        try store.write(Data(original.utf8), config)
        let a = Host(
            name: "Lab-PC", address: "192.0.2.50", port: 2022, user: "alice", key: "/tmp/example key")
        let b = Host(
            name: "cloud", address: "cloud.invalid", port: 2208, user: "bob", desktop: false, password: true)
        var trusted = a
        trusted.proxyEnabled = true
        precondition(trusted.route == .ai && b.route == .off)
        trusted.proxyMode = .codex
        try store.save(HostList(hosts: [trusted, b], selected: trusted.id))
        let routed = try store.load()
        precondition(routed.active?.route == .codex && routed.hosts.last?.route == .off)
        let list = HostList(hosts: [a, b], selected: b.id)
        try store.save(list)
        try store.save(list)
        let loaded = try store.load()
        precondition(loaded.active == b)
        let merged = try String(contentsOf: config, encoding: .utf8)
        precondition(a.alias == "Lab-PC" && merged.contains("Host Lab-PC\n"))
        precondition(merged.hasSuffix(original) && !merged.contains("Include"))
        precondition(!fm.fileExists(atPath: store.ssh.appendingPathComponent("zeus-remote.conf").path))
        let attributes = try fm.attributesOfItem(atPath: config.path)
        precondition(attributes[.posixPermissions] as? Int == 0o600)
        func query(_ h: Host) throws -> String {
            let process = Process()
            process.executableURL = URL(fileURLWithPath: "/usr/bin/ssh")
            process.arguments = ["-F", config.path, "-G", h.alias]
            let out = Pipe()
            process.standardOutput = out
            process.standardError = FileHandle.nullDevice
            try process.run()
            let result = out.fileHandleForReading.readDataToEndOfFile()
            process.waitUntilExit()
            precondition(process.terminationStatus == 0)
            return String(decoding: result, as: UTF8.self)
        }
        let first = try query(a)
        let second = try query(b)
        precondition(
            first.contains("hostname 192.0.2.50\n") && first.contains("user alice\n")
                && first.contains("port 2022\n") && first.contains("identityfile /tmp/example key"))
        precondition(
            second.contains("hostname cloud.invalid\n") && second.contains("port 2208\n")
                && second.contains("pubkeyauthentication false")
                && second.contains("preferredauthentications keyboard-interactive,password"))
        precondition(!second.contains("example key"))
        for invalid in ["-oProxyCommand=x", "abc\nProxyCommand bad", "127.0.0.1:22", "bad address", ""] {
            var h = b
            h.address = invalid
            precondition((try? h.validate()) == nil)
        }
        var unsafe = a
        unsafe.key = "/tmp/valid\nMatch all"
        precondition((try? unsafe.validate()) == nil)
        unsafe = a
        unsafe.port = 65536
        precondition((try? unsafe.validate()) == nil)
        try store.save(HostList())
        let preserved = try String(contentsOf: config, encoding: .utf8)
        precondition(preserved == original)
        for bad in [
            "", "-oProxyCommand=x", "host with space", "#foo", "a*", "a?", "bad\nHost hijack", "root@x",
            "../path", "a/b", "机器",
        ] {
            var host = a
            host.name = bad
            precondition((try? host.validate()) == nil)
        }
        var dupe = b
        dupe.name = "lab-pc"
        precondition((try? store.save(HostList(hosts: [a, dupe]))) == nil)
        for manual in ["Host LAB-pc\n", "  host=other \"Lab-PC\" # user\n", "Host one Lab-PC two\n"] {
            try store.write(Data(manual.utf8), config)
            precondition((try? store.save(list)) == nil)
            let untouched = try String(contentsOf: config, encoding: .utf8)
            precondition(untouched == manual)
        }
        let other = "# manual\nInclude ~/.ssh/other-*.conf\nHost *\n    ForwardAgent no\n"
        try store.write(Data(other.utf8), config)
        try store.save(list)
        var renamed = a
        renamed.name = "lab_2"
        try store.save(HostList(hosts: [renamed, b], selected: a.id))
        let edited = try String(contentsOf: config, encoding: .utf8)
        precondition(
            edited.hasSuffix(other) && !edited.contains("Host Lab-PC") && edited.contains("Host lab_2"))
        let saved = try store.load()
        precondition(saved.active?.id == a.id && saved.active?.alias == "lab_2")
        try store.write(Data(edited.replacingOccurrences(of: "Port 2022", with: "Port 2222").utf8), config)
        precondition((try? store.save(list)) == nil)
        try store.write(Data(other.utf8), config)
        precondition((try? store.save(list, validateOnly: true)) == nil)
        precondition((try? store.load()) == nil)
        try store.write(Data(edited.utf8), config)
        try store.save(HostList())
        let kept = try String(contentsOf: config, encoding: .utf8)
        precondition(kept == other)
        var oldList = list
        oldList.hosts[0].name = "Office PC"
        oldList.hosts[1].name = "personal"
        let legacyHosts = oldList.hosts.map { host -> String in
            var copy = host
            copy.name = "zeus-" + host.id
            return copy.config
        }
        let fragment = store.ssh.appendingPathComponent("zeus-remote.conf")
        let oldText = store.marker + legacyHosts.joined(separator: "\n") + "\nHost *\n"
        try store.write(try JSONEncoder().encode(oldList), store.file)
        try store.write(Data((store.include + original).utf8), config)
        try store.write(Data((oldText + "# custom\n").utf8), fragment)
        precondition((try? store.load()) == nil)
        let unchanged = try String(contentsOf: config, encoding: .utf8)
        precondition(unchanged == store.include + original)
        try store.write(Data(oldText.utf8), fragment)
        let migrated = try store.load()
        precondition(migrated.sshFormat == 2 && migrated.active?.id == b.id)
        precondition(migrated.hosts.map(\.alias) == ["ubuntu", "personal-2"])
        precondition(!fm.fileExists(atPath: fragment.path))
        let reread = try store.load()
        let result = try String(contentsOf: config, encoding: .utf8)
        precondition(reread.hosts == migrated.hosts && result.hasSuffix(original))
        precondition(!result.contains("Include") && !result.contains("Host zeus-"))
        print("PASS legacy migration, backup safety, stable IDs, reload")
        print("PASS profiles, ssh -G, name validation, collisions, rename, isolation, external edits")
    }
}
