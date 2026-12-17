"""Optional: exercise real macOS OpenSSH and askpass against a throwaway test peer."""

import os
import secrets
import socket
import sys
import tempfile
import threading
import time
from pathlib import Path
import paramiko

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "resources"))
import driver


class OnlyTestUser(paramiko.ServerInterface):
    def __init__(self):
        self.logins = 0
        self.done = threading.Event()
        self.commands = []
        self.test_password = secrets.token_hex(24)

    def check_auth_password(self, username, password):
        if username == "sample" and password == self.test_password:
            self.logins += 1
            return paramiko.AUTH_SUCCESSFUL
        return paramiko.AUTH_FAILED

    def get_allowed_auths(self, username):
        return "password"

    def check_channel_request(self, kind, chanid):
        return (
            paramiko.OPEN_SUCCEEDED
            if kind == "session"
            else paramiko.OPEN_FAILED_ADMINISTRATIVELY_PROHIBITED
        )

    def check_channel_exec_request(self, channel, command):
        self.commands.append(command)

        def respond():
            time.sleep(0.08)
            channel.sendall(b"/home/sample/zeus\n")
            channel.send_exit_status(0)
            channel.close()

        threading.Thread(target=respond, daemon=True).start()
        return True


def run():
    with socket.socket() as srv, tempfile.TemporaryDirectory(dir="/tmp") as td:
        srv.bind(("127.0.0.1", 0))
        srv.listen(1)
        srv.settimeout(12)
        port = srv.getsockname()[1]
        peer = OnlyTestUser()
        host_key = paramiko.RSAKey.generate(2048)
        root = Path(td)

        def serve():
            sock, _ = srv.accept()
            with paramiko.Transport(sock) as transport:
                transport.add_server_key(host_key)
                transport.start_server(server=peer)
                channels = []
                while transport.is_active() and not peer.done.is_set():
                    chan = transport.accept(0.2)
                    if chan is not None:
                        channels.append(chan)

        thread = threading.Thread(target=serve, daemon=True)
        thread.start()
        (root / "hosts").write_text(
            f"[127.0.0.1]:{port} ssh-rsa {host_key.get_base64()}\n"
        )
        ask = root / "ask"
        ask.write_text("#!/bin/sh\nprintf '%s\\n' \"$TEST_ONLY\"\n")
        ask.chmod(0o700)
        os.environ.update(
            TEST_ONLY=peer.test_password,
            SSH_ASKPASS=str(ask),
            SSH_ASKPASS_REQUIRE="force",
        )
        alias = "loopback-test"
        conf = root / "config"
        conf.write_text(f"""Host {alias}
 HostName 127.0.0.1
 Port {port}
 User sample
 UserKnownHostsFile {root}/hosts
 StrictHostKeyChecking yes
 PreferredAuthentications keyboard-interactive,password
 PubkeyAuthentication no
 ControlMaster auto
 ControlPersist 15m
 ControlPath {root}/ctrl
""")
        session = driver.Session(alias, conf, "111111111111")
        try:
            assert session.connect() == "/home/sample/zeus"
            assert session.control("check")
            assert session.connect() == "/home/sample/zeus"
            assert peer.logins == 1 and len(peer.commands) == 2
            assert peer.test_password not in conf.read_text()
            assert session.control("stop")
            print(
                "PASS password via SSH_ASKPASS on a random loopback port, reuse and disconnect"
            )
        finally:
            peer.done.set()
            thread.join(2)
            os.environ.pop("TEST_ONLY", None)


if __name__ == "__main__":
    run()
