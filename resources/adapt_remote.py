"""Remote Linux probe. No package installation, privilege changes or data migration."""

import hashlib
import json
import os
from pathlib import Path
import platform
import re
import shutil
import signal
import stat
import sys
import tempfile
import time

CANDIDATES = ("/var/cache", "/var/tmp", "/tmp", "/scratch", "/local", "/mnt/local")
LOCAL = {"ext2", "ext3", "ext4", "xfs", "btrfs", "zfs", "overlay", "f2fs", "bcachefs"}
MIN_FREE = 2 * 1024**3


def suitable(fs, restricted, free):
    return fs in LOCAL and not restricted and free >= MIN_FREE


def worth_moving(fs, home_ms, disk_ms):
    shared = fs.startswith(
        (
            "nfs",
            "fuse",
            "cifs",
            "smb",
            "ceph",
            "lustre",
            "gpfs",
            "9p",
            "gluster",
            "virtiofs",
        )
    )
    return home_ms >= (25 if shared else 100) and disk_ms * 3 < home_ms


def mount_info():
    mounts = {}
    for row in Path("/proc/self/mountinfo").read_text().splitlines():
        info, detail = row.split(" - ", 1)
        words = info.split()
        path = re.sub(r"\\([0-7]{3})", lambda m: chr(int(m.group(1), 8)), words[4])
        mounts[Path(path)] = (detail.split()[0], set(words[5].split(",")), words[2])
    return mounts


def mount(path, mounts):
    for p in (path, *path.parents):
        if p in mounts:
            return mounts[p]
    return "unknown", set(), "-"


def timing(folder):
    # Use only small private test files. Never benchmark project files.
    with tempfile.TemporaryDirectory(prefix=".zeus-bench-", dir=folder) as tmp:
        start = time.monotonic()
        for i in range(8):
            f = Path(tmp) / str(i)
            f.write_bytes(b"z" * 4096)
            if len(f.read_bytes()) != 4096:
                raise OSError("short read")
            f.unlink()
        return max(0.01, round((time.monotonic() - start) * 1000, 2))


def private_dir(path):
    st = path.lstat()
    if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.getuid() or st.st_mode & 0o077:
        raise RuntimeError("非私有缓存")


def prepare(home, root, alias, legacy=False):
    """Never remove, move, copy or replace existing remote files."""
    marker = root / ".zeus-owner"
    identity = alias + "\n" + str(home) + "\n"
    try:
        root.mkdir(mode=0o700)
        fresh = True
    except FileExistsError:
        fresh = False
    private_dir(root)
    agent = root / ".vscode-server"
    user = home / ".vscode-server"
    if fresh:
        with marker.open("x") as stream:
            stream.write(identity)
    elif legacy and not marker.exists():
        # The Mac must already own the exact legacy mapping and both links.
        private_dir(agent)
        if any(
            not (agent / n).is_symlink() or os.readlink(agent / n) != str(user / n)
            for n in ("extensions", "data")
        ):
            raise RuntimeError("旧路径无法确认")
        with marker.open("x") as stream:
            stream.write(identity)
    if (
        marker.is_symlink()
        or not marker.is_file()
        or marker.stat().st_size > 4096
        or marker.read_text() != identity
    ):
        raise RuntimeError("已有其他缓存")
    agent.mkdir(mode=0o700, exist_ok=True)
    private_dir(agent)
    if (agent / "cli").is_symlink():
        raise RuntimeError("意外的运行目录链接")
    user.mkdir(mode=0o700, exist_ok=True)
    if user.is_symlink() or user.stat().st_uid != os.getuid():
        raise RuntimeError("已有自定义安装目录")
    for name in ("extensions", "data"):
        dst = user / name
        dst.mkdir(mode=0o700, exist_ok=True)
        if dst.is_symlink() or dst.stat().st_uid != os.getuid():
            raise RuntimeError("已有自定义数据目录")
        link = agent / name
        if not os.path.lexists(link):
            link.symlink_to(dst, target_is_directory=True)
        if not link.is_symlink() or os.readlink(link) != str(dst):
            raise RuntimeError("数据链接已被调整")


def eligible(parent, home, mounts):
    if (
        not parent.is_dir()
        or parent.resolve() != parent
        or not os.access(parent, os.W_OK | os.X_OK)
    ):
        return False
    for d in (parent, *parent.parents):
        st = d.stat()
        if st.st_uid not in (0, os.getuid()) or (
            st.st_mode & 0o022 and not st.st_mode & stat.S_ISVTX
        ):
            return False
    fs, flags, dev = mount(parent, mounts)
    if dev == mount(home, mounts)[2] or parent.stat().st_dev == home.stat().st_dev:
        return False
    return suitable(fs, bool(flags & {"ro", "noexec"}), shutil.disk_usage(parent).free)


def fingerprint(home, fs, arch):
    parts = [str(home), str(os.getuid()), str(home.stat().st_dev), fs, arch]
    for file in ["/proc/sys/kernel/random/boot_id", "/proc/1/stat"]:
        try:
            data = Path(file).read_text()
            parts.append(
                data if file.endswith("boot_id") else data.rsplit(")", 1)[1].split()[19]
            )
        except (OSError, IndexError):
            pass
    return hashlib.sha256("\n".join(parts).encode()).hexdigest()[:20]


def detect(req):
    alias = req["alias"]
    if not re.fullmatch("zeus-[0-9a-f]{12}", alias) or platform.system() != "Linux":
        raise ValueError()
    home = Path.home().resolve()
    mounts = mount_info()
    fs = mount(home, mounts)[0]
    arch = platform.machine()
    distro = "Linux"
    try:
        values = dict(
            row.split("=", 1)
            for row in Path("/etc/os-release").read_text().splitlines()
            if "=" in row
        )
        distro = (
            " ".join(values.get(k, "").strip('"') for k in ("ID", "VERSION_ID")).strip()
            or distro
        )
    except OSError:
        pass
    key = fingerprint(home, fs, arch)
    agent = home / ".vscode-server"
    result = dict(
        system=distro,
        arch=arch,
        uid=os.getuid(),
        fs=fs,
        instance=key,
        container=any(Path(p).exists() for p in ("/.dockerenv", "/run/.containerenv"))
        or mount(Path("/"), mounts)[0] == "overlay",
        cache=None,
        reason="home",
        server=(agent / "cli/servers").is_dir(),
        codex=any(
            p.is_file()
            for p in agent.glob("extensions/openai.chatgpt-*/package.json")
            if ".vsctmp" not in str(p)
        ),
    )
    if req.get("custom"):
        return dict(result, reason="custom")
    suffix = f"zeus-{os.getuid()}-{alias[5:]}"
    previous = req.get("previous")
    quick = req.get("instance") == key
    if quick and not previous:
        return dict(result, quick=True)
    if not quick:
        result["home_ms"] = timing(home)
        if not worth_moving(fs, result["home_ms"], 0):
            return result
    result["reason"] = "unavailable"
    roots = [Path(folder) / suffix for folder in CANDIDATES]
    legacy = Path("/var/cache/zeus-remote")
    if previous == str(legacy) and os.getuid() == 0:
        roots.insert(0, legacy)
    roots.sort(key=lambda root: str(root) != previous)
    tested = set()
    for root in roots:
        try:
            if not eligible(root.parent, home, mounts):
                continue
            if quick and str(root) != previous:
                continue
            if not quick:
                dev = root.parent.stat().st_dev
                if dev in tested:
                    continue
                ms = timing(root.parent)
                if not worth_moving(fs, result["home_ms"], ms):
                    tested.add(dev)
                    continue
                result["disk_ms"] = ms
            prepare(home, root, alias, legacy=(root == legacy))
            result.update(
                cache=str(root),
                disk=mount(root.parent, mounts)[0],
                reason="cache",
                quick=quick,
                server=(root / ".vscode-server/cli/servers").is_dir(),
            )
            break
        except (RuntimeError, OSError):
            continue
    if quick and not result["cache"]:
        return detect(dict(req, instance=None))
    return result


if __name__ == "__main__":
    os.umask(0o077)

    def stop(*args):
        raise TimeoutError()

    signal.signal(signal.SIGALRM, stop)
    signal.alarm(8)
    try:
        print(
            "ZEUS_PROBE="
            + json.dumps(detect(json.load(sys.stdin)), separators=(",", ":"))
        )
    except (OSError, RuntimeError, ValueError, IndexError, KeyError):
        print("ZEUS_PROBE={}")
