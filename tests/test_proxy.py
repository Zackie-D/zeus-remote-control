"""Offline tests for port ownership, real shell expansion and restoration."""

import io
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "resources"))
import proxy_local as local
import proxy_remote as remote

CLIENT = "192.0.2.1 54321 192.0.2.2 22"


class ProxyTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix="Zeus home ")
        self.addCleanup(directory.cleanup)
        self.home = Path(directory.name)

    def shell(self, name, rc, connection):
        cmd = 'set -u; . "$1"; . "$1"; /usr/bin/env'
        output = subprocess.check_output(
            ["/bin/" + name, "-c", cmd, "-", str(rc)],
            env=dict(
                HOME=str(self.home),
                SSH_CONNECTION=connection,
                NO_PROXY=".corp",
                no_proxy="private",
                HTTP_PROXY="old",
            ),
            text=True,
        )
        return dict(row.split("=", 1) for row in output.splitlines() if "=" in row)

    def test_zsh_and_bash_only_affect_current_master(self):
        for shell, file in [("bash", ".bashrc"), ("zsh", ".zshenv")]:
            with self.subTest(shell=shell):
                rc = self.home / file
                old = b"export MY_SETTING='unchanged'\n"
                rc.write_bytes(old)
                rc.chmod(0o640)
                with remote.scoped_env(self.home, shell, CLIENT, 17898):
                    env = self.shell(shell, rc, CLIENT)
                    self.assertTrue(remote.matches(env, 17898))
                    self.assertEqual(
                        env["no_proxy"], "localhost,127.0.0.1,::1,.corp,private"
                    )
                    self.assertEqual(env["MY_SETTING"], "unchanged")
                    other = self.shell(shell, rc, CLIENT.replace("54321", "54322"))
                    self.assertNotIn("ZEUS_PROXY_URL", other)
                    self.assertEqual(other["HTTP_PROXY"], "old")
                self.assertEqual(rc.read_bytes(), old)
                self.assertEqual(rc.stat().st_mode & 0o777, 0o640)

    def test_missing_file_and_interruption(self):
        rc = self.home / ".zshenv"
        with self.assertRaises(KeyboardInterrupt):
            with remote.scoped_env(self.home, "zsh", CLIENT, 17898):
                with (
                    self.assertRaises(RuntimeError),
                    remote.scoped_env(self.home, "zsh", CLIENT, 17899),
                ):
                    self.fail("second lease accepted")
                raise KeyboardInterrupt()
        self.assertFalse(rc.exists())

    def test_preserve_concurrent_edit_and_reject_links(self):
        rc = self.home / ".zshenv"
        with remote.scoped_env(self.home, "zsh", CLIENT, 17897):
            with rc.open("ab") as f:
                f.write(b"# manual edit\n")
        self.assertEqual(rc.read_bytes(), b"# manual edit\n")
        with self.assertRaises(RuntimeError):
            remote.put(rc, b"bad", b"old")
        (self.home / ".bashrc").symlink_to(rc)
        with (
            self.assertRaises(RuntimeError),
            remote.scoped_env(self.home, "bash", CLIENT, 17898),
        ):
            self.fail("link followed")
        self.assertEqual(rc.read_bytes(), b"# manual edit\n")

    def test_choose_an_unowned_port_and_check_bind_address(self):
        with patch.object(
            remote,
            "listeners",
            side_effect=lambda p: ["127.0.0.1:17897"] if p == 17897 else [],
        ):
            self.assertEqual(remote.choose_port(), 17898)
            self.assertEqual(remote.choose_port(17903), 17903)
            self.assertEqual(remote.choose_port(8888), 17898)
            remote.check_listener(17897)
        for entries in [
            ["0.0.0.0:17897"],
            ["[::]:17897"],
            ["127.0.0.1:17897", "*:17897"],
        ]:
            with patch.object(remote, "listeners", return_value=entries):
                with self.assertRaises(RuntimeError):
                    remote.choose_port()
                with self.assertRaises(RuntimeError):
                    remote.check_listener(17897)

    def test_failed_setup_only_cancels_own_forward(self):
        session = Mock(base=["ssh"], alias="zeus-123456abcdef")
        session.run.return_value = "17908"
        child = Mock(stdout=io.BytesIO(b"FAILED\n"), stdin=io.BytesIO())
        with (
            patch.object(local, "check_proxy"),
            patch.object(local, "mux") as mux,
            patch.object(local.subprocess, "Popen", return_value=child),
            patch.object(local.select, "select", return_value=([child.stdout], [], [])),
        ):
            with self.assertRaises(RuntimeError), local.lease(session, 7897):
                self.fail("unverified relay")
        self.assertEqual([c.args[1] for c in mux.call_args_list], ["forward", "cancel"])
        spec = mux.call_args_list[0].args[2]
        self.assertTrue(spec.startswith("127.0.0.1:17908:127.0.0.1:"))
        self.assertEqual(spec, mux.call_args_list[1].args[2])

    def test_quit_during_setup_does_not_wait_for_remote_hello(self):
        session = Mock(base=["ssh"], alias="test-host")
        session.run.return_value = "17908"
        child = Mock(stdout=io.BytesIO(), stdin=io.BytesIO(), returncode=0)
        owner = io.BytesIO()
        with (
            patch.object(local, "check_proxy"),
            patch.object(local, "mux") as mux,
            patch.object(local.subprocess, "Popen", return_value=child),
            patch.object(local.select, "select", side_effect=[([], [], []), ([owner], [], [])]),
            self.assertRaises(InterruptedError),
            local.lease(session, 7897, owner=owner),
        ):
            self.fail("quit during setup opened a relay")
        self.assertTrue(child.stdin.closed)
        self.assertEqual([c.args[1] for c in mux.call_args_list], ["forward", "cancel"])

    def test_owner_close_revokes_forward_once_even_if_setup_is_blocked(self):
        import os
        import threading
        read, write = os.pipe()
        released = threading.Event()
        cancel = Mock(side_effect=released.set)
        with os.fdopen(read, "rb") as owner, local.owner_timeout(owner, timeout=1) as pending:
            pending.callback(cancel)
            os.close(write)
            self.assertTrue(released.wait(2))
            pending.close()
        cancel.assert_called_once()

    def test_orphaned_helper_expires_even_during_blocked_cleanup(self):
        program = """
import sys,time,proxy_local
with proxy_local.owner_timeout(sys.stdin, timeout=0.2):
    print("armed",flush=True)
    time.sleep(5)
"""
        child = subprocess.Popen([sys.executable, "-B", "-c", program],
                                 cwd=Path(local.__file__).parent, stdin=subprocess.PIPE,
                                 stdout=subprocess.PIPE, text=True)
        try:
            self.assertEqual(child.stdout.readline().strip(), "armed")
            child.stdin.close()
            self.assertEqual(child.wait(timeout=2), 1)
        finally:
            if child.poll() is None:
                child.kill()
                child.wait()
            child.stdout.close()
            child.stdin.close()

    def test_never_cancel_a_rejected_forward(self):
        session = Mock(base=["ssh"], alias="zeus-123456abcdef")
        session.run.return_value = "17908"
        with (
            patch.object(local, "check_proxy"),
            patch.object(local, "mux", side_effect=RuntimeError("denied")) as mux,
        ):
            with self.assertRaises(RuntimeError), local.lease(session, 7897):
                self.fail("forward refused")
        mux.assert_called_once()
        self.assertEqual(mux.call_args.args[1], "forward")

    def test_transient_tls_failure_is_visible_and_retried_once(self):
        client = Mock()
        client.getresponse.return_value.status = 405
        with patch.object(
            remote.http.client, "HTTPSConnection", side_effect=[OSError(), client]
        ) as factory:
            result = remote.head_test(17898, "auth.openai.com", "/oauth/token")
        self.assertEqual(factory.call_count, 2)
        self.assertIn("405", result)
        self.assertIn("重试", result)
        client.set_tunnel.assert_called_once_with("auth.openai.com", 443)
        self.assertEqual(client.request.call_args.args, ("HEAD", "/oauth/token"))
        self.assertEqual(
            set(client.request.call_args.kwargs["headers"]), {"User-Agent"}
        )
        client.close.assert_called_once()

    def test_merge_existing_zshenv_exceptions(self):
        rc = self.home / ".zshenv"
        original = b"export NO_PROXY=.internal"
        rc.write_bytes(original)
        with remote.scoped_env(self.home, "zsh", CLIENT, 17897):
            config = self.shell("zsh", rc, CLIENT)
            self.assertIn(".internal", config["no_proxy"].split(","))
            self.assertTrue(remote.matches(config, 17897))
        self.assertEqual(rc.read_bytes(), original)

    def test_minimal_linux_without_ss_skips_foreign_listener(self):
        import socket

        header = " sl local_address rem_address st\n"
        loopback = socket.htonl(0x7F000001)
        v4 = (
            header
            + f" 0: {loopback:08X}:{17897:04X} 00000000:0000 0A\n 1: 00000000:{17898:04X} 00000000:0000 01\n"
        )
        v6 = header + f" 0: {'0' * 32}:{17899:04X} {'0' * 32}:0000 0A\n"
        with (
            patch.object(
                remote.subprocess, "check_output", side_effect=FileNotFoundError("ss")
            ),
            patch.object(
                Path,
                "read_text",
                autospec=True,
                side_effect=lambda p: {"/proc/net/tcp": v4, "/proc/net/tcp6": v6}[
                    str(p)
                ],
            ),
        ):
            self.assertEqual(remote.choose_port(), 17898)
            remote.check_listener(17897)
            with self.assertRaises(RuntimeError):
                remote.check_listener(17899)
            self.assertEqual(remote.choose_port(17899), 17898)

    def test_missing_ss_and_incomplete_proc_fail_closed(self):
        with patch.object(
            remote.subprocess, "check_output", side_effect=FileNotFoundError("ss")
        ):
            for data in ["", "sl local_address rem_address st\n 1: bad row\n"]:
                with (
                    patch.object(Path, "read_text", return_value=data),
                    self.assertRaises(RuntimeError),
                ):
                    remote.choose_port()
            with (
                patch.object(Path, "read_text", side_effect=PermissionError()),
                self.assertRaises(RuntimeError),
            ):
                remote.choose_port()

    def test_bash_login_profile_and_command_shell_restore(self):
        for name in (None, ".profile", ".bash_login", ".bash_profile"):
            with self.subTest(name=name), tempfile.TemporaryDirectory() as folder:
                self.home = Path(folder)
                expected = self.home / (name or ".profile")
                if name:
                    expected.write_bytes(b"export ORIGINAL=yes")
                with remote.scoped_env(self.home, "bash", CLIENT, 17898):
                    self.assertTrue(expected.exists())
                    self.assertTrue(
                        remote.matches(self.shell("bash", expected, CLIENT), 17898)
                    )
                    self.assertTrue(
                        remote.matches(
                            self.shell("bash", self.home / ".bashrc", CLIENT), 17898
                        )
                    )
                self.assertFalse((self.home / ".bashrc").exists())
                if name:
                    self.assertEqual(expected.read_bytes(), b"export ORIGINAL=yes")
                else:
                    self.assertFalse(expected.exists())

    def test_login_file_is_not_shadowed_and_setup_rolls_back(self):
        (self.home / ".profile").write_text("export OLD=yes")
        profile = self.home / ".bash_profile"
        profile.symlink_to(self.home / ".profile")
        with (
            self.assertRaises(RuntimeError),
            remote.scoped_env(self.home, "bash", CLIENT, 17897),
        ):
            self.fail("link followed")
        self.assertFalse((self.home / ".bashrc").exists())
        self.assertEqual((self.home / ".profile").read_text(), "export OLD=yes")

    def leave_stale_lease(self):
        # Simulate abrupt host shutdown without running Python finally blocks.
        subprocess.run(
            [
                sys.executable,
                "-IB",
                "-c",
                """
import sys,os
from pathlib import Path
sys.path.insert(0,sys.argv[1])
import proxy_remote as r
with r.scoped_env(Path(sys.argv[2]),"bash",sys.argv[3],17897):
    os._exit(0)
""",
                str(Path(remote.__file__).parent),
                str(self.home),
                CLIENT,
            ],
            check=True,
        )

    def test_recover_orphan_after_abrupt_shutdown(self):
        rc = self.home / ".bashrc"
        original = b"export SETTINGS=keep"
        rc.write_bytes(original)
        self.leave_stale_lease()
        self.assertIn(b"# >>> Zeus Remote", rc.read_bytes())
        with remote.scoped_env(self.home, "bash", CLIENT, 17898):
            self.assertEqual(rc.read_bytes().count(b"# >>> Zeus Remote"), 1)
        self.assertEqual(rc.read_bytes(), original)
        self.assertFalse((self.home / ".profile").exists())
        self.assertEqual(
            [f.name for f in (self.home / ".local/share/zeus-remote/proxy").iterdir()],
            ["lease.lock"],
        )

    def test_no_recovery_over_user_changes_or_bad_backup(self):
        rc = self.home / ".bashrc"
        rc.write_bytes(b"export SETTINGS=keep")
        self.leave_stale_lease()
        content = rc.read_bytes()
        rc.write_bytes(content + b"\\n# preserve manual change")
        with (
            self.assertRaises(RuntimeError),
            remote.scoped_env(self.home, "bash", CLIENT, 17898),
        ):
            self.fail("replaced a changed file")
        self.assertTrue(rc.read_bytes().endswith(b"manual change"))
        rc.write_bytes(content)
        next(
            (self.home / ".local/share/zeus-remote/proxy").glob("*.before")
        ).write_bytes(b"changed")
        with (
            self.assertRaises(RuntimeError),
            remote.scoped_env(self.home, "bash", CLIENT, 17898),
        ):
            self.fail("used a changed backup")
        self.assertEqual(rc.read_bytes(), content)

    def test_marker_without_receipt_does_not_authorize_restoring_files(self):
        base = self.home / ".local/share/zeus-remote/proxy"
        base.mkdir(parents=True)
        guard = base / ("f" * 24)
        guard.write_bytes(b"preserve")
        rc = self.home / ".zshenv"
        original = remote.rc_block(CLIENT, 17897, guard)
        rc.write_bytes(original)
        with (
            self.assertRaises(RuntimeError),
            remote.scoped_env(self.home, "zsh", CLIENT, 17898),
        ):
            self.fail("accepted marker without receipt")
        self.assertEqual(rc.read_bytes(), original)
        self.assertEqual(guard.read_bytes(), b"preserve")
