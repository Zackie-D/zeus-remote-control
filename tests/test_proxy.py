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
        session.run.return_value = "17898"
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
        self.assertTrue(spec.startswith("127.0.0.1:17898:127.0.0.1:"))
        self.assertEqual(spec, mux.call_args_list[1].args[2])

    def test_never_cancel_a_rejected_forward(self):
        session = Mock(base=["ssh"], alias="zeus-123456abcdef")
        session.run.return_value = "17898"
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
