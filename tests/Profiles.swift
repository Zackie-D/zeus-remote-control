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
        let a = Host(name: "local", address: "192.0.2.50", port: 2022, user: "alice", key: "/tmp/example key")
        let b = Host(
            name: "cloud", address: "cloud.invalid", port: 2208, user: "bob", desktop: false, password: true)
        let list = HostList(hosts: [a, b], selected: b.id)
        try store.save(list)
        try store.save(list)
        let loaded = try store.load()
        precondition(loaded.active == b)
        let merged = try String(contentsOf: config, encoding: .utf8)
        precondition(merged == store.include + original)
        let attributes = try fm.attributesOfItem(atPath: store.managed.path)
        precondition(attributes[.posixPermissions] as? Int == 0o600)
        func query(_ h: Host) throws -> String {
            let process = Process()
            process.executableURL = URL(fileURLWithPath: "/usr/bin/ssh")
            process.arguments = ["-F", store.managed.path, "-G", h.alias]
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
        try store.write(Data("unrelated".utf8), store.managed)
        precondition((try? store.save(list)) == nil)
        print("PASS profiles, ssh -G, existing config, isolation, validation")
    }
}
