#!/usr/bin/python3
"""Install the workspace part of a VS Code profile on Linux, preserving UI-only extensions on the client."""

import socket, json, pathlib, re, subprocess, sys, os

home = pathlib.Path.home()
root = home / ".vscode-server"
servers = [
    p
    for p in (root / "cli/servers").glob("Stable-*/server/bin/code-server")
    if p.is_file()
]
if not servers:
    raise SystemExit("请先从 Mac 打开一次 VS Code 远程工作区。")
server = max(servers, key=lambda p: p.stat().st_mtime)
tool = [
    str(server),
    "--extensions-dir",
    str(root / "extensions"),
    "--user-data-dir",
    str(root / "data"),
    "--telemetry-level",
    "off",
]
requested = json.load(sys.stdin)
if not isinstance(requested, dict) or any(
    not re.fullmatch(r"[a-zA-Z0-9_-]+\.[a-zA-Z0-9_-]+", i)
    or not re.fullmatch(r"[.0-9A-Za-z+-]+", v)
    for i, v in requested.items()
):
    raise SystemExit("扩展清单格式无效。")


def versions():
    raw = subprocess.check_output(
        tool + ["--list-extensions", "--show-versions"], text=True
    )
    return {
        l.split("@")[0].lower(): l.split("@")[-1] for l in raw.splitlines() if "@" in l
    }


installed = versions()
todo = [name + "@" + v for name, v in requested.items() if installed.get(name) != v]
print(
    f"需要核对的工作区扩展共 {len(requested)} 个，待安装或版本不同的有 {len(todo)} 个。",
    flush=True,
)
if "check" not in sys.argv:
    try:
        with socket.create_connection(("127.0.0.1", 17897), timeout=1):
            pass
    except OSError:
        pass
    else:
        os.environ["HTTPS_PROXY"] = os.environ["HTTP_PROXY"] = "http://127.0.0.1:17897"
    os.environ["NO_PROXY"] = "localhost,127.0.0.1"
    for n in range(0, len(todo), 6):
        args = tool.copy()
        for item in todo[n : n + 6]:
            args += ["--install-extension", item]
        subprocess.run(args, timeout=400)
installed = versions()
missing = [name + "@" + v for name, v in requested.items() if installed.get(name) != v]
if missing:
    raise SystemExit("尚未同步：" + "，".join(missing))
print("工作区扩展已匹配。主题、语言包等本机扩展继续在 Mac 上运行。")
