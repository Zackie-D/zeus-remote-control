"""Reversible, account-local VS Code application routes. No shell-wide exports."""

import contextlib
import ctypes
import grp
import hashlib
import json
import os
import pwd
import re
import shlex
import stat
import sys
import tempfile
from pathlib import Path

# The standalone SSH command prepends these dependencies (python -c has no __file__).
if "__file__" in globals():
    from code_settings import members, parse

APP_MODES = {
    "ai": ("codex", "claude"),
    "codex": ("codex",),
    "claude": ("claude",),
    "extensions": ("codex", "claude"),
    "session": (),
    "off": (),
}
# Keep old processes from sending traffic to a different policy after a mode switch.
ROUTE_BASE = {
    "session": 17897,
    "ai": 17908,
    "codex": 17919,
    "claude": 17930,
    "extensions": 17941,
}


def ports(mode):
    if mode == "off":
        return range(0)
    start = ROUTE_BASE[mode]
    return range(start, start + 11)


APP_PATTERNS = {
    "codex": "openai.chatgpt-*/bin/linux-*/codex",
    "claude": "anthropic.claude-code-*/resources/native-binary/claude",
}


def owned(path, directory=False):
    info = path.lstat()
    kind = stat.S_ISDIR if directory else stat.S_ISREG
    # Ubuntu commonly uses 0775 with a private primary group.
    private = True
    if info.st_mode & 0o020:
        group = grp.getgrgid(info.st_gid)
        user = pwd.getpwuid(os.getuid())
        private = (
            user.pw_gid == group.gr_gid
            and group.gr_name == user.pw_name
            and set(group.gr_mem) <= {user.pw_name}
        )
    if (
        not kind(info.st_mode)
        or info.st_uid != os.getuid()
        or info.st_mode & 0o6002
        or not private
    ):
        raise RuntimeError("扩展目录或文件权限不安全，未修改。")
    return info


def check_tree(path, home):
    if home not in path.parents:
        raise RuntimeError("扩展路径越界")
    for parent in path.parents:
        if parent == home:
            break
        if parent.is_symlink() or parent.exists():
            owned(parent, True)


def launcher(app, guard, pid, port):
    # Match the extension host, not a user invoking the same binary from their shell.
    # The original inode stays in the same directory as all its companion resources.
    return (
        """#!/bin/bash
# Zeus Remote application proxy
real="${0%/*}/.zeus-original-"""
        + app
        + """"
if [[ -f """
        + shlex.quote(str(guard))
        + """ ]] && kill -0 """
        + str(pid)
        + """ 2>/dev/null; then
    while IFS= read -r -d '' arg; do
        if [[ "$arg" == --type=extensionHost ]]; then
            if [[ "${NO_PROXY-}" != "${no_proxy-}" ]]; then
                NO_PROXY="${NO_PROXY-}${no_proxy:+,$no_proxy}"
            fi
            export NO_PROXY="localhost,127.0.0.1,::1${NO_PROXY:+,$NO_PROXY}"
            export no_proxy="$NO_PROXY"
            export HTTP_PROXY=http://127.0.0.1:"""
        + str(port)
        + """
            export HTTPS_PROXY="$HTTP_PROXY" http_proxy="$HTTP_PROXY" https_proxy="$HTTP_PROXY"
            break
        fi
    done < "/proc/$PPID/cmdline"
fi
exec -a "$0" "$real" "$@"
"""
    ).encode()


def digest(data):
    return hashlib.sha256(data).hexdigest()


def replace_bytes(path, data, mode):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        os.fchmod(tmp.fileno(), mode)
        tmp.write(data)
    os.replace(tmp.name, path)


def exchange(entry, backup):
    # No hard links or interval without an executable, including on JuiceFS.
    libc = ctypes.CDLL(None, use_errno=True)
    paths = os.fsencode(entry), os.fsencode(backup)
    if sys.platform == "darwin":  # Local regression tests use RENAME_SWAP.
        result = libc.renamex_np(*paths, 2)
    elif sys.platform.startswith("linux") and hasattr(libc, "renameat2"):
        result = libc.renameat2(
            -100, paths[0], -100, paths[1], 2
        )  # AT_FDCWD, RENAME_EXCHANGE
    else:
        raise RuntimeError("系统不支持原子交换，已停止按应用分流。")
    if result:
        raise OSError(ctypes.get_errno(), "扩展目录不支持原子交换，请检查磁盘或权限。")


def remove_setting(raw, key, value):
    text, obj = parse(raw)
    if obj.get(key) != value:
        return raw
    entries = members(text, text.index("{"))
    start, _, end = entries[key]
    after = re.match(r"\s*,", text[end:])
    if after:
        i = end + after.end() - 1
        result = raw[:start] + raw[end:i] + raw[i + 1 :]
    else:
        result = raw[:start] + raw[end:]
        if len(entries) > 1:
            i = text.rindex(",", 0, start)
            result = result[:i] + result[i + 1 :]
        if len(entries) == 1:
            # JSONC permits a trailing comma, even after the last managed key.
            tail = re.match(r"\s*,", raw[end:])
            if tail:
                i = start + tail.end() - 1
                result = result[:i] + result[i + 1 :]
    del obj[key]
    if parse(result)[1] != obj:
        raise ValueError("远端 VS Code 设置发生变化，请核对代理配置。")
    return result


class AppRoutes:
    """One ledger per exclusive lease. Restore only unchanged, owned launchers."""

    def __init__(self, home, base, guard, port, mode, put):
        self.home = home
        self.root = home / ".vscode-server"
        self.settings = self.root / "data/Machine/settings.json"
        self.ledger = base / "app-routes.json"
        self.data = {"guard": guard.name, "apps": {}}
        self.guard, self.port, self.mode, self.put = guard, port, mode, put
        self.installed = {}

    def save(self):
        replace_bytes(self.ledger, json.dumps(self.data).encode(), 0o600)

    def edit_settings(self):
        path = self.settings
        check_tree(path, self.home)
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        if (path.is_symlink() or path.exists()) and owned(
            path
        ).st_size > 4 * 1024 * 1024:
            raise RuntimeError("远端 VS Code 设置过大，未修改。")
        previous = path.read_bytes() if path.exists() else None
        raw = (previous or b"{}").decode("utf-8-sig")
        text, old = parse(raw)
        wanted = {"http.useLocalProxyConfiguration": False}
        if self.mode == "extensions":
            wanted.update(
                {
                    "http.proxy": f"http://127.0.0.1:{self.port}",
                    "http.proxySupport": "override",
                }
            )
        for key, value in wanted.items():
            if key in old and old[key] != value:
                raise RuntimeError("远端已有自定义 " + key + "，请核对后再开启分流。")
        added = {k: v for k, v in wanted.items() if k not in old}
        if not added:
            return
        start = text.index("{") + 1
        fragment = json.dumps(added, separators=(",", ": "))[1:-1] + (
            "," if old else ""
        )
        result = raw[:start] + fragment + raw[start:]
        if parse(result)[1] != {**old, **added}:
            raise ValueError("无法合并远端 VS Code 设置")
        bom = b"\xef\xbb\xbf" if (previous or b"").startswith(b"\xef\xbb\xbf") else b""
        changed = bom + result.encode()
        self.data["settings"] = {
            "keys": added,
            "absent": previous is None,
            "empty": previous == b"",
            "installed": digest(changed),
        }
        self.save()
        self.put(path, changed, previous)

    def restore_settings(self, record):
        path = self.settings
        check_tree(path, self.home)
        if not path.exists():
            return
        owned(path)
        current = path.read_bytes()
        raw = current.decode("utf-8-sig")
        keys = record["keys"]
        if not keys.keys() <= {
            "http.proxy",
            "http.proxySupport",
            "http.useLocalProxyConfiguration",
        }:
            raise ValueError("代理恢复记录无效")
        if digest(current) == record["installed"] and record["absent"]:
            if path.read_bytes() == current and not path.is_symlink():
                path.unlink()
            return
        if digest(current) == record["installed"]:
            text, parsed = parse(raw)
            start = text.index("{") + 1
            fragment = json.dumps(keys, separators=(",", ": "))[1:-1] + (
                "," if len(parsed) > len(keys) else ""
            )
            if not raw.startswith(fragment, start):
                raise ValueError("无法验证 VS Code 设置的原始内容。")
            raw = raw[:start] + raw[start + len(fragment) :]
        else:
            for key, val in keys.items():
                raw = remove_setting(raw, key, val)
        before = (
            b"\xef\xbb\xbf" if current.startswith(b"\xef\xbb\xbf") else b""
        ) + raw.encode()
        if record["empty"] and digest(current) == record["installed"]:
            before = b""
        if current != before:
            self.put(path, before, current)

    def candidates(self, modes):
        root = self.root / "extensions"
        check_tree(root / "test", self.home)
        for app in modes:
            for entry in root.glob(APP_PATTERNS[app]):
                check_tree(entry, self.home)
                yield entry

    def refresh(self):
        for entry in self.candidates(APP_MODES[self.mode]):
            key = str(entry.relative_to(self.root))
            if key in self.installed:
                if not os.path.samestat(self.installed[key], entry.lstat()):
                    raise RuntimeError("插件启动文件已被更新，请核对扩展后重新连接。")
                continue
            info = owned(entry)
            if info.st_nlink != 1 or not info.st_mode & 0o100:
                raise RuntimeError("AI 插件启动文件不可安全管理，请检查扩展目录。")
            backup = entry.with_name(".zeus-original-" + entry.name)
            if backup.is_symlink() or backup.exists():
                raise RuntimeError("已有同名启动文件，保留原样。")
            script = launcher(entry.name, self.guard, os.getpid(), self.port)
            self.data["apps"][key] = [info.st_dev, info.st_ino, digest(script)]
            self.save()
            with backup.open("xb") as out:
                out.write(script)
                os.fchmod(out.fileno(), 0o700)
            if not os.path.samestat(entry.lstat(), info):
                raise RuntimeError("插件正在更新，请重试。")
            exchange(entry, backup)
            self.installed[key] = entry.lstat()
            if not os.path.samestat(backup.lstat(), info):
                exchange(entry, backup)
                raise RuntimeError("插件在配置时更新，请重新连接。")

    def recover(self):
        if not self.ledger.exists() and not self.ledger.is_symlink():
            return
        owned(self.ledger)
        record = json.loads(self.ledger.read_text())
        if not re.fullmatch("[0-9a-f]{24}", record["guard"]):
            raise ValueError("代理恢复记录无效")
        (self.ledger.parent / record["guard"]).unlink(missing_ok=True)
        # Never take a destination path from a recovery record.
        for entry in self.candidates(APP_PATTERNS):
            key = str(entry.relative_to(self.root))
            if key not in record["apps"]:
                continue
            dev, ino, checksum = record["apps"][key]
            backup = entry.with_name(".zeus-original-" + entry.name)
            info = owned(entry)
            if not backup.exists():
                if info.st_size < 16384 and digest(entry.read_bytes()) == checksum:
                    raise RuntimeError("原始 AI 插件文件缺失，请重新安装该插件。")
                continue
            old = owned(backup)
            if old.st_size < 16384 and digest(backup.read_bytes()) == checksum:
                # Setup stopped before the exchange.
                backup.unlink()
                continue
            if (old.st_dev, old.st_ino) != (dev, ino):
                raise RuntimeError("插件备份已改变，未覆盖。")
            if info.st_size < 16384 and digest(entry.read_bytes()) == checksum:
                os.replace(backup, entry)
            else:
                # A third party replaced the entry. Keep its update and the old backup.
                print("AI 插件已更新，保留新文件和原文件备份。", file=sys.stderr)
        if "settings" in record:
            self.restore_settings(record["settings"])
        self.ledger.unlink()

    @contextlib.contextmanager
    def apply(self):
        if self.mode not in APP_MODES or self.mode == "off":
            raise ValueError("无效的分流模式")
        self.recover()
        if self.mode == "session":
            yield lambda: None
            return
        if not Path("/bin/bash").is_file():
            raise RuntimeError("按应用分流需要 /bin/bash。")
        try:
            self.edit_settings()
            self.refresh()
            yield self.refresh
        finally:
            self.recover()
