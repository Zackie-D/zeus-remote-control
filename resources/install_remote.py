"""Run by the selected host's python3 over SSH. No shell rc files or root access."""

import base64
import json
import os
from pathlib import Path
import sys
import tempfile


def install(home, data):
    root = home / ".local/share/zeus-remote"
    if root.is_symlink() or not root.resolve().is_relative_to(home.resolve()):
        raise ValueError("远程组件目录不安全")
    for name, encoded in data.items():
        target = root / name
        if (
            not target.resolve().is_relative_to(root.resolve())
            or target.is_symlink()
            or ".." in Path(name).parts
            or Path(name).is_absolute()
        ):
            raise ValueError("无效的组件路径")
        raw = base64.b64decode(encoded, validate=True)
        mode = 0o700 if name.startswith("bin/") or name.endswith(".sh") else 0o600
        if target.exists() and target.read_bytes() == raw:
            if target.stat().st_mode & 0o777 != mode:
                target.chmod(mode)
            continue
        target.parent.mkdir(exist_ok=True, parents=True)
        with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as stream:
            stream.write(raw)
            os.fchmod(stream.fileno(), mode)
        os.replace(stream.name, target)


if __name__ == "__main__":
    os.umask(0o077)
    install(Path.home(), json.load(sys.stdin))
