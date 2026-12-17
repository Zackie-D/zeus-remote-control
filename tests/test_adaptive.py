"""Offline tests for host isolation, cache rebuild and editable VS Code settings."""

import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "resources"))
import adapt_remote as remote
import adapt as local
import code_settings as settings

ALIAS = "zeus-0123456789ab"
OTHER = "zeus-456789abcdef"
TARGET = "/var/tmp/zeus-123-0123456789ab"


class AdaptiveTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.base = Path(d.name).resolve()
        self.home = self.base / "home"
        self.home.mkdir()
        self.disk = self.base / "disk"
        self.disk.mkdir()
        self.cfg = self.base / "settings.json"
        self.state = self.base / "hosts" / ALIAS[5:]
        self.state.mkdir(parents=True)

    def test_fast_home_and_same_storage_are_skipped(self):
        self.assertFalse(remote.worth_moving("ext4", 5, 1))
        self.assertFalse(remote.worth_moving("fuse.juicefs", 360, 240))
        self.assertTrue(remote.worth_moving("nfs4", 72, 1))
        self.assertTrue(remote.worth_moving("ext4", 230, 8))
        self.assertFalse(remote.suitable("tmpfs", False, 10**10))
        self.assertFalse(remote.suitable("xfs", True, 10**10))
        self.assertFalse(remote.suitable("xfs", False, 10**6))
        self.assertFalse(remote.suitable("fuse.juicefs", False, 10**10))
        self.assertTrue(remote.suitable("overlay", False, 10**10))

    def test_cache_keeps_persistent_state_and_repairs_missing_links(self):
        root = self.disk / "cache"
        remote.prepare(self.home, root, ALIAS)
        agent = root / ".vscode-server"
        original = self.home / ".vscode-server"
        for d in ("data", "extensions"):
            self.assertEqual((agent / d).resolve(), original / d)
        (original / "data/test").write_bytes(b"personal")
        (agent / "data").unlink()
        remote.prepare(self.home, root, ALIAS)
        self.assertEqual((agent / "data/test").read_bytes(), b"personal")
        self.assertEqual(root.stat().st_mode & 0o777, 0o700)
        with self.assertRaises(RuntimeError):
            remote.prepare(self.home, root, OTHER)
        self.assertFalse((agent / "cli").exists())

    def test_foreign_cache_and_bad_symlinks_are_untouched(self):
        root = self.disk / "foreign"
        root.mkdir()
        with self.assertRaises(RuntimeError):
            remote.prepare(self.home, root, ALIAS)
        self.assertEqual(list(root.iterdir()), [])
        cache = self.disk / "cache"
        remote.prepare(self.home, cache, ALIAS)
        link = cache / ".vscode-server/extensions"
        link.unlink()
        link.symlink_to(self.disk)
        with self.assertRaises(RuntimeError):
            remote.prepare(self.home, cache, ALIAS)
        self.assertEqual(link.resolve(), self.disk)

    def test_preserve_comments_user_entries_and_nested_keys(self):
        raw = """{
  // a comment and a fake "remote.SSH.serverInstallPath": {}
  "editor.fontSize": 15,
  "nested": {"remote.SSH.serverInstallPath":{"bad":"}"}},
  "remote.SSH.serverInstallPath": {
    /* keep */ "lab":"/custom",
  },
}"""
        self.cfg.write_text(raw)
        self.assertEqual(settings.get(self.cfg, ALIAS), None)
        settings.change(self.cfg, ALIAS, None, TARGET, self.state)
        self.assertEqual(settings.get(self.cfg, ALIAS), TARGET)
        self.assertEqual(settings.get(self.cfg, "lab"), "/custom")
        self.assertIn("/* keep */", self.cfg.read_text())
        changed = self.cfg.read_bytes()
        settings.change(self.cfg, ALIAS, TARGET, TARGET, self.state)
        self.assertEqual(changed, self.cfg.read_bytes())
        settings.change(self.cfg, ALIAS, TARGET, None, self.state)
        self.assertEqual(settings.get(self.cfg, ALIAS), None)
        self.assertEqual(settings.get(self.cfg, "lab"), "/custom")
        self.assertIn("// a comment", self.cfg.read_text())

    def test_user_override_and_invalid_settings_never_rewritten(self):
        for raw in [
            '{"remote.SSH.serverInstallPath":{"' + ALIAS + '":"/mine"}}',
            '{"remote.SSH.serverInstallPath":false}',
            '{"x":1,"x":2}',
            '{"editor.": ',
        ]:
            self.cfg.write_text(raw)
            with self.assertRaises(ValueError):
                settings.change(self.cfg, ALIAS, None, TARGET, self.state)
            self.assertEqual(self.cfg.read_text(), raw)

    def test_network_and_manual_precedence(self):
        self.assertTrue(local.recommend(160, 900))
        self.assertTrue(local.recommend(12, 350))
        self.assertFalse(local.recommend(2, 60000))
        local.save(self.state, {"compression": True})
        self.assertTrue(local.compression(self.state))
        (self.state / "ssh-compression").write_text("0")
        self.assertFalse(local.compression(self.state))
        (self.state / "ssh-compression").write_text("auto")
        self.assertTrue(local.compression(self.state))
        self.assertFalse(local.compression(self.base / "other"))

    def test_reject_paths_from_remote(self):
        self.assertTrue(local.valid_path(ALIAS, TARGET))
        for s in [
            "/usr",
            "/var/tmp/../etc",
            "/tmp/cache",
            "/var/tmp/zeus-123-456789abcdef",
            TARGET + ";evil",
            TARGET + "\n",
        ]:
            self.assertFalse(local.valid_path(ALIAS, s))

    def test_different_aliases_share_one_file_without_overwriting(self):
        settings.change(self.cfg, ALIAS, None, TARGET, self.state)
        settings.change(self.cfg, OTHER, None, "/elsewhere", self.state)
        settings.change(self.cfg, ALIAS, TARGET, None, self.state)
        self.assertEqual(settings.get(self.cfg, OTHER), "/elsewhere")
        json.loads(self.cfg.read_text())

    def test_host_rename_keeps_cache_identity_and_custom_paths(self):
        from types import SimpleNamespace

        session = SimpleNamespace(alias="Dev-GPU", state=self.state)
        settings.change(self.cfg, ALIAS, None, TARGET, self.state)
        local.save(self.state, dict(owned=TARGET))
        data = dict(instance="a" * 20, uid=123, cache=TARGET, reason="cache")
        with (
            patch.object(local, "query", return_value=data) as q,
            patch.object(local, "measure", return_value=(10, 800)),
        ):
            for old, new in [(ALIAS, "Dev-GPU"), ("Dev-GPU", "GPU2")]:
                session.alias = new
                self.assertEqual(local.update(session, settings=self.cfg), TARGET)
                self.assertEqual(q.call_args.args[1]["alias"], ALIAS)
                self.assertIsNone(settings.get(self.cfg, old))
                self.assertEqual(settings.get(self.cfg, new), TARGET)
                self.assertEqual(local.read(self.state)["ssh_host"], new)
            settings.change(self.cfg, "Mine", None, "/custom", self.state)
            session.alias = "Mine"
            data.update(cache=None, reason="custom")
            local.update(session, settings=self.cfg)
            self.assertIsNone(settings.get(self.cfg, "GPU2"))
            self.assertEqual(settings.get(self.cfg, "Mine"), "/custom")
            self.assertTrue(q.call_args.args[1]["custom"])

    def test_first_run_repeat_instance_replacement_and_disable(self):
        from types import SimpleNamespace

        session = SimpleNamespace(alias=ALIAS, state=self.state)
        data = dict(
            instance="a" * 20,
            fs="fuse.juicefs",
            uid=123,
            arch="x86_64",
            system="ubuntu",
            home_ms=300,
            disk_ms=3,
            cache=TARGET,
            disk="overlay",
            reason="cache",
        )
        with (
            patch.object(local, "query", return_value=data) as q,
            patch.object(local, "measure", return_value=(130, 600)) as speed,
        ):
            self.assertEqual(local.update(session, settings=self.cfg), TARGET)
            self.assertEqual(settings.get(self.cfg, ALIAS), TARGET)
            self.assertTrue(local.compression(self.state))
            data.update(quick=True)
            self.assertEqual(local.update(session, settings=self.cfg), TARGET)
            self.assertEqual(q.call_args.args[1]["instance"], "a" * 20)
            speed.assert_called_once()
            data.update(
                quick=False, instance="b" * 20, cache=None, reason="home", fs="ext4"
            )
            speed.return_value = (8, 20000)
            self.assertIsNone(local.update(session, settings=self.cfg))
            self.assertEqual(speed.call_count, 2)
            self.assertIsNone(settings.get(self.cfg, ALIAS))
            self.assertFalse(local.compression(self.state))
            local.update(session, "off", self.cfg)
            self.assertIsNone(local.update(session, settings=self.cfg))
            self.assertEqual(q.call_count, 3)

    def test_failed_probe_releases_only_its_owned_mapping(self):
        from types import SimpleNamespace

        session = SimpleNamespace(alias=ALIAS, state=self.state)
        self.cfg.write_text(
            json.dumps({settings.KEY: {ALIAS: TARGET, OTHER: "/personal"}})
        )
        local.save(self.state, dict(owned=TARGET))
        with patch.object(local, "query", side_effect=TimeoutError()):
            local.update(session, settings=self.cfg)
        self.assertIsNone(settings.get(self.cfg, ALIAS))
        self.assertEqual(settings.get(self.cfg, OTHER), "/personal")
        self.assertIn("未完成", local.report(self.state))

    def test_external_edit_and_off_preserve_user_override(self):
        from types import SimpleNamespace

        session = SimpleNamespace(alias=ALIAS, state=self.state)
        self.cfg.write_text(json.dumps({settings.KEY: {ALIAS: "/custom"}}))
        local.save(self.state, dict(owned=TARGET))
        original = self.cfg.read_bytes()
        with (
            patch.object(
                local,
                "query",
                return_value=dict(
                    uid=123, instance="a" * 20, reason="custom", cache=None
                ),
            ) as q,
            patch.object(local, "measure", return_value=(8, 20000)),
        ):
            local.update(session, "force", self.cfg)
            self.assertTrue(q.call_args.args[1]["custom"])
        local.update(session, "off", self.cfg)
        self.assertEqual(original, self.cfg.read_bytes())

    def test_cold_container_missing_cache_rebuilt_without_copying_user_content(self):
        from shutil import rmtree

        mounts = {self.home: ("nfs4", set(), "0:2"), self.disk: ("xfs", set(), "0:1")}

        def sample(p):
            return 150 if p == self.home else 2

        with (
            patch.object(Path, "home", return_value=self.home),
            patch.object(remote.platform, "system", return_value="Linux"),
            patch.object(remote, "mount_info", return_value=mounts),
            patch.object(remote, "CANDIDATES", (str(self.disk),)),
            patch.object(remote, "eligible", return_value=True),
            patch.object(remote, "timing", side_effect=sample) as probe,
        ):
            result = remote.detect(dict(alias=ALIAS))
            root = Path(result["cache"])
            self.assertTrue(root.is_dir())
            (self.home / ".vscode-server/data/demo").write_text("survives")
            rmtree(root)
            replay = remote.detect(
                dict(alias=ALIAS, previous=str(root), instance=result["instance"])
            )
            self.assertEqual(result["cache"], replay["cache"])
            self.assertEqual(
                (root / ".vscode-server/data/demo").read_text(), "survives"
            )
            self.assertEqual(probe.call_count, 2)
            with patch.object(remote, "eligible", return_value=False):
                result = remote.detect(
                    dict(alias=ALIAS, previous=str(root), instance=result["instance"])
                )
                self.assertIsNone(result["cache"])
                self.assertEqual(result["reason"], "unavailable")

    def test_patch_existing_last_trailing_comma_and_preserve_bom(self):
        self.cfg.write_bytes(
            b"\xef\xbb\xbf"
            + (
                '{"remote.SSH.serverInstallPath":{"a":"/a","'
                + ALIAS
                + '":"/path", /* comment */ },}'
            ).encode()
        )
        settings.change(self.cfg, ALIAS, "/path", None, self.state)
        self.assertIsNone(settings.get(self.cfg, ALIAS))
        self.assertEqual(settings.get(self.cfg, "a"), "/a")
        self.assertTrue(self.cfg.read_bytes().startswith(b"\xef\xbb\xbf"))
        self.assertIn("/* comment */", self.cfg.read_text())
