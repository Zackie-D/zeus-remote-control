"""App-specific proxy policies tested without a network or a user's VS Code data."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "resources"))
import app_routes
import proxy_local as local
import proxy_remote as remote

CLIENT = "192.0.2.1 12345 192.0.2.2 22"
PORT = 17899


class RoutingTests(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory(prefix="Zeus routing ")
        self.addCleanup(t.cleanup)
        self.home = Path(t.name).resolve()
        if not Path("/proc/self/cmdline").exists():
            original = app_routes.launcher

            def simulate_parent(*args):
                return original(*args).replace(
                    b'"/proc/$PPID/cmdline"', b'"$HOME/parent"'
                )

            hook = patch.object(app_routes, "launcher", side_effect=simulate_parent)
            hook.start()
            self.addCleanup(hook.stop)
        self.code = self.home / ".vscode-server"
        self.ext = self.code / "extensions"
        self.settings = self.code / "data/Machine/settings.json"
        self.settings.parent.mkdir(parents=True)
        self.original = b'{\n  // keep\n  "editor.fontSize": 12,\n}\n'
        self.settings.write_bytes(self.original)
        self.codex = self.fixture(
            "openai.chatgpt-1.2.3-linux-x64/bin/linux-x86_64/codex"
        )
        self.claude = self.fixture(
            "anthropic.claude-code-1.0.0/resources/native-binary/claude"
        )
        self.other = self.fixture("acme.other-1.2.3/bin/linux-x86_64/codex")

    def fixture(self, relative):
        p = self.ext / relative
        p.parent.mkdir(parents=True)
        p.write_text(
            '#!/bin/sh\nprintf "%s\\n" "$HTTP_PROXY" "$https_proxy" "$NO_PROXY" "$1"\n'
        )
        p.chmod(0o755)
        return p

    def run_app(self, p, plugin=True):
        (self.home / "parent").write_bytes(
            b"--type=extensionHost\0" if plugin else b"shell\0"
        )
        cmd = [
            "/bin/bash",
            "-c",
            '"$1" "argument with spaces"; :',
            "--type=extensionHost" if plugin else "shell",
            str(p),
        ]
        env = {
            "HOME": str(self.home),
            "PATH": "/usr/bin:/bin",
            "NO_PROXY": "internal",
            "no_proxy": "corp",
        }
        values = subprocess.check_output(cmd, env=env, text=True).splitlines()
        self.assertEqual(values[-1], "argument with spaces")
        self.assertEqual(values[0], values[1])
        if values[0]:
            self.assertEqual(values[2], "localhost,127.0.0.1,::1,internal,corp")
        return values[0]

    def route(self, mode="ai"):
        return remote.scoped_env(self.home, "bash", CLIENT, PORT, mode)

    def test_selective_modes_do_not_export_shell_proxy(self):
        for mode, ai, claude in [
            ("ai", True, True),
            ("codex", True, False),
            ("claude", False, True),
            ("extensions", True, True),
        ]:
            original = self.codex.stat().st_ino
            with self.subTest(mode=mode), self.route(mode):
                self.assertFalse((self.home / ".bashrc").exists())
                self.assertFalse((self.home / ".profile").exists())
                self.assertEqual(
                    self.run_app(self.codex), remote.url(PORT) if ai else ""
                )
                self.assertEqual(
                    self.run_app(self.claude), remote.url(PORT) if claude else ""
                )
                self.assertEqual(self.run_app(self.other), "")
                self.assertEqual(self.run_app(self.codex, False), "")
                config = self.settings.read_text()
                self.assertIn('"http.useLocalProxyConfiguration": false', config)
                self.assertEqual(remote.url(PORT) in config, mode == "extensions")
            self.assertEqual(original, self.codex.stat().st_ino)
            self.assertEqual(self.settings.read_bytes(), self.original)
            self.assertEqual(self.run_app(self.codex), "")

    def test_new_extension_and_concurrent_settings_edit(self):
        self.settings.unlink()
        with self.route() as refresh:
            new = self.fixture("openai.chatgpt-2.3.4/bin/linux-aarch64/codex")
            refresh()
            refresh()
            self.assertEqual(self.run_app(new), remote.url(PORT))
            config = json.loads(self.settings.read_text())
            config["editor.fontSize"] = 14
            self.settings.write_text(json.dumps(config))
        self.assertEqual(json.loads(self.settings.read_text()), {"editor.fontSize": 14})
        self.assertEqual(self.run_app(new), "")

    def test_no_silent_widening_or_user_proxy_override(self):
        with self.assertRaises(ValueError):
            local.command("serve", PORT, "ai;echo bad")
        self.assertIn("ai", local.command("serve", PORT))
        self.settings.write_text('{"http.proxy": "http://custom.invalid"}')
        with self.assertRaises(RuntimeError), self.route("extensions"):
            self.fail("user proxy replaced")
        self.assertEqual(
            json.loads(self.settings.read_text())["http.proxy"], "http://custom.invalid"
        )
        self.assertEqual(self.run_app(self.codex), "")
        self.assertFalse((self.home / ".bashrc").exists())

    def test_skip_foreign_edits_and_deny_symlinks(self):
        target = self.home / "custom"
        self.codex.rename(target)
        self.codex.symlink_to(target)
        with self.assertRaises(RuntimeError), self.route():
            self.fail("followed a link")
        self.assertTrue(self.codex.is_symlink())
        self.assertEqual(self.run_app(target), "")
        self.codex.unlink()
        target.rename(self.codex)
        with self.route("codex"):
            changed = self.codex.with_name("new")
            changed.write_bytes(b"upgrade")
            changed.replace(self.codex)
        self.assertEqual(self.codex.read_bytes(), b"upgrade")

    def test_shipped_command_has_no_remote_import_dependency(self):
        for mode in ("ai", "codex", "claude", "extensions"):
            out = subprocess.check_output(
                local.command("check", app_routes.ports(mode).start, mode),
                shell=True,
                text=True,
                cwd=self.home,
                env={"PATH": "/usr/bin:/bin"},
            )
            self.assertEqual(out.strip(), "ENV_OK")

    def test_modes_cannot_reuse_old_session_tunnel(self):
        with patch.object(remote, "listeners", return_value=[]):
            for mode in ("ai", "codex", "claude", "extensions"):
                port = remote.choose_port(17898, mode)
                self.assertNotIn(port, app_routes.ports("session"))
                self.assertEqual(remote.choose_port(port, mode), port)
                for other in set(app_routes.APP_MODES) - {mode}:
                    self.assertNotIn(port, app_routes.ports(other))
        self.assertFalse(
            remote.expected({"http_proxy": remote.url(port)}, 0, "off", "SSH")
        )

    def test_exchange_failure_rolls_back_settings_and_original(self):
        original = self.codex.stat().st_ino
        with (
            patch.object(app_routes, "exchange", side_effect=OSError("unsupported")),
            self.assertRaises(OSError),
            self.route("codex"),
        ):
            self.fail("unavailable filesystem accepted")
        self.assertEqual(self.settings.read_bytes(), self.original)
        self.assertEqual(original, self.codex.stat().st_ino)
        self.assertFalse(self.codex.with_name(".zeus-original-codex").exists())

    def test_expected_process_environment_by_mode(self):
        env = {k: remote.url(PORT) for k in remote.KEYS}
        env.update(
            NO_PROXY="localhost,127.0.0.1,::1", no_proxy="localhost,127.0.0.1,::1"
        )
        for kind in ["扩展宿主", "VS Code Server", "Codex", "Claude Code"]:
            self.assertEqual(
                remote.expected(env, PORT, "ai", kind), kind in ("Codex", "Claude Code")
            )
            self.assertTrue(remote.expected(env, PORT, "session", kind))
            self.assertFalse(remote.expected(env, 0, "off", kind))
            self.assertFalse(remote.expected(env, PORT + 1, "ai", kind))
            self.assertTrue(remote.expected({}, 0, "off", kind))

    def test_stale_app_route_uses_no_proxy_and_recovers(self):
        code = """import sys, os
from pathlib import Path
import proxy_remote as m
with m.scoped_env(Path(sys.argv[1]), "bash", sys.argv[2], 17899, "ai"):
    os._exit(0)
"""
        subprocess.run(
            [sys.executable, "-B", "-c", code, str(self.home), CLIENT],
            cwd=Path(remote.__file__).parent,
            check=True,
        )
        self.assertEqual(self.run_app(self.codex), "")
        with self.route("session"):
            self.assertTrue((self.home / ".bashrc").exists())
            self.assertEqual(self.run_app(self.codex), "")
            self.assertEqual(self.settings.read_bytes(), self.original)
