"""Small Linux-side helper, sent on stdin or as a python3 -c program by the Mac."""

import contextlib
import fcntl
import hashlib
import http.client
import json
import os
import re
import select
import shlex
import signal
import socket
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

# proxy_local prepends dependencies for the self-contained SSH payload.
if "__file__" in globals():
    from app_routes import APP_MODES, APP_PATTERNS, ROUTE_BASE, AppRoutes, ports

KEYS = ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy")
LOCAL = ("localhost", "127.0.0.1", "::1")


def url(port):
    return f"http://127.0.0.1:{port}"


def kernel_listeners(port):
    """Use the current network namespace on minimal Linux images without iproute2."""
    found = []
    for table, digits in (("tcp", 8), ("tcp6", 32)):
        try:
            rows = Path("/proc/net", table).read_text().splitlines()
            if (
                not rows
                or "local_address" not in rows[0]
                or "st" not in rows[0].split()
            ):
                raise ValueError("invalid header")
            for row in rows[1:]:
                fields = row.split()
                address, number = fields[1].split(":")
                if not (
                    re.fullmatch(r"[a-fA-F0-9]+", address)
                    and len(address) == digits
                    and re.fullmatch(r"[a-fA-F0-9]{4}", number)
                    and re.fullmatch(r"[a-fA-F0-9]{2}", fields[3])
                ):
                    raise ValueError("invalid socket table")
                if int(fields[3], 16) != 10 or int(number, 16) != port:
                    continue
                # Only a single IPv4 127.0.0.1 binding passes check_listener().
                if table == "tcp":
                    host = socket.inet_ntoa(int(address, 16).to_bytes(4, sys.byteorder))
                else:
                    host = "[IPv6]"
                found.append(f"{host}:{port}")
        except FileNotFoundError:
            if table == "tcp6" and not Path("/proc/net/if_inet6").exists():
                continue
            raise RuntimeError(
                "缺少 ss，且系统未提供完整的 TCP 监听表。请安装 iproute2。"
            ) from None
        except (OSError, ValueError, IndexError):
            raise RuntimeError(
                "无法核验远端回环监听。请允许读取 /proc/net/tcp 或安装 iproute2。"
            ) from None
    return found


def listeners(port):
    try:
        rows = subprocess.check_output(
            ["ss", "-H", "-ltn", "sport = :" + str(port)], text=True, timeout=5
        )
    except FileNotFoundError:
        return kernel_listeners(port)
    return [line.split()[3] for line in rows.splitlines() if line.strip()]


def check_listener(port):
    if listeners(port) != ["127.0.0.1:" + str(port)]:
        raise RuntimeError(
            "未检测到专属回环监听，请核对 SSH 转发和 GatewayPorts 设置。"
        )


def choose_port(preferred=0, mode="session"):
    available = list(ports(mode))
    if preferred in available:
        available.remove(preferred)
        available.insert(0, preferred)
    for port in available:
        if not listeners(port):
            return port
    raise RuntimeError("当前模式没有空闲端口，未接管已有监听。")


def rc_block(connection, port, guard):
    # SSH_CONNECTION identifies the authenticated multiplexed connection, not just the user.
    if not re.fullmatch(r"[a-fA-F0-9:.]+ [0-9]+ [a-fA-F0-9:.]+ [0-9]+", connection):
        raise ValueError("不能识别 SSH 会话")
    return f"""# >>> Zeus Remote proxy {guard.name}
if [ "${{SSH_CONNECTION-}}" = {shlex.quote(connection)} ] && [ -f {shlex.quote(str(guard))} ] && kill -0 {os.getpid()} 2>/dev/null; then
    if [ "${{NO_PROXY-}}" != "${{no_proxy-}}" ]; then
        export NO_PROXY="${{NO_PROXY-}}${{no_proxy:+,$no_proxy}}"
    fi
    case "${{NO_PROXY-}}," in
        localhost,127.0.0.1,::1,*) ;;
        *) export NO_PROXY="localhost,127.0.0.1,::1${{NO_PROXY:+,$NO_PROXY}}" ;;
    esac
    export no_proxy="$NO_PROXY"
    export ZEUS_PROXY_URL={url(port)}
    export HTTP_PROXY="$ZEUS_PROXY_URL" HTTPS_PROXY="$ZEUS_PROXY_URL"
    export http_proxy="$ZEUS_PROXY_URL" https_proxy="$ZEUS_PROXY_URL"
fi
# <<< Zeus Remote proxy {guard.name}
""".encode()


def put(path, data, expected):
    if path.is_symlink() or (
        path.exists()
        and (
            not path.is_file()
            or path.stat().st_uid != os.getuid()
            or path.stat().st_nlink != 1
        )
    ):
        raise RuntimeError("启动文件是链接或不可安全修改，已停止。")
    before = path.read_bytes() if path.exists() else None
    if before != expected:
        raise RuntimeError("启动文件同时发生变化，请重试。")
    old_mode = path.stat().st_mode & 0o777 if path.exists() else 0o600
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as file:
        file.write(data)
        os.fchmod(file.fileno(), old_mode)
    if path.is_symlink() or (path.read_bytes() if path.exists() else None) != before:
        Path(file.name).unlink(missing_ok=True)
        raise RuntimeError("启动文件同时发生变化，请重试。")
    os.replace(file.name, path)


def receipt(before, installed):
    def digest(data):
        return hashlib.sha256(data).hexdigest()

    return (
        ("-" if before is None else digest(before)) + " " + digest(installed)
    ).encode()


def recover(rc, base):
    # Only called with the remote account's exclusive lease. A marker alone
    # never authorizes restoring a file or deleting concurrent edits.
    if rc.is_symlink() or not rc.is_file():
        return
    current = rc.read_bytes()
    marker = re.search(rb"(?m)^# >>> Zeus Remote proxy ([a-f0-9]{24})$", current)
    if not marker:
        return
    guard = base / marker[1].decode("ascii")
    record = base / (guard.name + rc.name + ".pending")
    backup = base / (guard.name + rc.name + ".before")
    if guard.is_symlink() or record.is_symlink() or backup.is_symlink():
        raise RuntimeError("无法安全恢复代理设置。")
    before = backup.read_bytes() if backup.is_file() else None
    if not record.is_file() or record.read_bytes() != receipt(before, current):
        raise RuntimeError("代理启动文件或备份有变更，已保留原文件，请检查 Zeus 标记。")
    if guard.is_file():
        guard.unlink()
    if before is None:
        if rc.is_symlink() or rc.read_bytes() != current:
            raise RuntimeError("启动文件已更改")
        rc.unlink()
    else:
        put(rc, before, current)
        backup.unlink()
    record.unlink()


@contextlib.contextmanager
def env_file(rc, base, guard, block):
    if rc.is_symlink() or (rc.exists() and not rc.is_file()):
        raise RuntimeError("启动文件不可安全修改")
    existed = rc.exists()
    original = rc.read_bytes() if existed else b""
    if b"# >>> Zeus Remote proxy " in original:
        raise RuntimeError("发现未清理的 Zeus 代理片段，请检查启动文件。")
    if existed:
        backup = base / (guard.name + rc.name + ".before")
        with backup.open("xb") as file:
            os.fchmod(file.fileno(), 0o600)
            file.write(original)
    # Noninteractive Bash often returns early. Other profiles run first
    # so their existing proxy exclusions are included.
    append = rc.name != ".bashrc" and bool(original)
    if append:
        block = b"\n" + block
    installed = original + block if append else block + original
    pending = base / (guard.name + rc.name + ".pending")
    before = original if existed else None
    with pending.open("xb") as file:
        os.fchmod(file.fileno(), 0o600)
        file.write(receipt(before, installed))
    put(rc, installed, before)
    try:
        yield
    finally:
        if rc.is_file() and not rc.is_symlink():
            current = rc.read_bytes()
            if block in current:
                restored = current.replace(block, b"", 1)
                if not existed and not restored:
                    rc.unlink()
                else:
                    put(rc, restored, current)
                pending.unlink(missing_ok=True)
            else:
                print(
                    "启动文件被编辑，已停用代理，请检查 Zeus 标记。",
                    file=sys.stderr,
                )
        if (
            existed
            and rc.is_file()
            and not rc.is_symlink()
            and rc.read_bytes() == original
        ):
            backup.unlink(missing_ok=True)


@contextlib.contextmanager
def scoped_env(home, shell, connection, port, mode="session"):
    name = {"zsh": ".zshenv", "bash": ".bashrc"}.get(Path(shell).name)
    if not name and mode == "session":
        raise RuntimeError("远端代理注入支持 Bash 和 Zsh。")
    files = [home / name] if name else []
    if name == ".bashrc":
        # OpenSSH runs a login shell when Remote-SSH sends the setup script
        # on stdin. Bash reads only the first available login profile.
        profiles = [home / f for f in (".bash_profile", ".bash_login", ".profile")]
        files.append(
            next((f for f in profiles if f.exists() or f.is_symlink()), profiles[-1])
        )
    base = home / ".local/share/zeus-remote/proxy"
    if not base.resolve().is_relative_to(home.resolve()):
        raise RuntimeError("代理目录越界")
    base.mkdir(parents=True, exist_ok=True, mode=0o700)
    with (base / "lease.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError("远端账号已有 Zeus 代理会话，未接管。")
        guard = base / os.urandom(12).hex()
        routes = AppRoutes(home, base, guard, port, mode, put)
        with contextlib.ExitStack() as stack:
            refresh = stack.enter_context(routes.apply())
            for rc in files:
                recover(rc, base)
                if mode == "session":
                    stack.enter_context(
                        env_file(rc, base, guard, rc_block(connection, port, guard))
                    )
            try:
                guard.touch(mode=0o600, exist_ok=False)
                yield refresh
            finally:
                guard.unlink(missing_ok=True)


def matches(env, port):
    return all(env.get(k) == url(port) for k in KEYS) and all(
        set(LOCAL) <= set(env.get(k, "").split(",")) for k in ("NO_PROXY", "no_proxy")
    )


MANAGED_URLS = {url(p) for mode in ROUTE_BASE for p in ports(mode)}


def expected(env, port, mode, kind):
    app = {"Codex": "codex", "Claude Code": "claude"}.get(kind)
    if port and (mode == "session" or app in APP_MODES[mode]):
        return matches(env, port)
    return not any(env.get(k) in MANAGED_URLS for k in KEYS)


def process_report(port, mode="session"):
    groups = {"VS Code Server": [], "扩展宿主": [], "Codex": [], "Claude Code": []}
    for proc in Path("/proc").glob("[0-9]*"):
        try:
            if proc.stat().st_uid != os.getuid():
                continue
            exe = os.readlink(proc / "exe")
            if "/.vscode-server/" not in exe:
                continue
            binary = (
                Path(exe)
                .name.removesuffix(" (deleted)")
                .removeprefix(".zeus-original-")
            )
            if binary == "codex":
                kind = "Codex"
            elif binary == "claude":
                kind = "Claude Code"
            elif Path(exe).name.startswith("code-"):
                kind = "VS Code Server"
            elif Path(exe).name == "node":
                # Classify by fixed flags. Never return command lines or environment values.
                args = (proc / "cmdline").read_bytes().split(b"\0")
                if b"--type=extensionHost" in args:
                    kind = "扩展宿主"
                elif any(a.endswith(b"/server-main.js") for a in args):
                    kind = "VS Code Server"
                else:
                    continue
            else:
                continue
            env = {}
            for item in (proc / "environ").read_bytes().split(b"\0"):
                key, _, val = item.partition(b"=")
                if key in (
                    b"HTTP_PROXY",
                    b"HTTPS_PROXY",
                    b"http_proxy",
                    b"https_proxy",
                    b"NO_PROXY",
                    b"no_proxy",
                ):
                    env[key.decode()] = val.decode(errors="replace")
            groups[kind].append(expected(env, port, mode, kind))
        except OSError:
            continue
    return groups


def head_test(port, site, path, retry=True):
    try:
        if port:
            client = http.client.HTTPSConnection("127.0.0.1", port, timeout=8)
            client.set_tunnel(site, 443)
        else:
            client = http.client.HTTPSConnection(site, timeout=8)
        try:
            client.request(
                "HEAD", path, headers={"User-Agent": "Zeus-Remote-Diagnostics"}
            )
            result = client.getresponse()
            return f"{site}  HTTP {result.status}"
        finally:
            client.close()
    except (OSError, http.client.HTTPException) as e:
        if retry:
            return head_test(port, site, path, retry=False) + "（已重试一次）"
        return site + "  连接失败 · " + type(e).__name__


def report(port, mode):
    if port:
        check_listener(port)
        if not expected(os.environ, port, mode, "SSH"):
            raise RuntimeError("当前 SSH 会话未继承托管代理，请重新连接。")
    print("远端回环端口 " + str(port) if port else "未启用 Zeus 代理，检测直连")
    if port:
        print("普通 SSH 终端 · " + ("使用代理" if mode == "session" else "不注入代理"))
        print("以下为主动测试代理通道，不能证明所有应用都经过代理。")
        if mode != "session":
            root = Path.home() / ".vscode-server/extensions"
            for app in APP_MODES[mode]:
                found = any(
                    p.with_name(".zeus-original-" + app).exists()
                    for p in root.glob(APP_PATTERNS[app])
                )
                print(
                    app
                    + (
                        " · 已设置启动入口"
                        if found
                        else " · 未发现兼容版本，请检查远端扩展"
                    )
                )
    targets = [
        ("auth.openai.com", "/oauth/token"),
        ("chatgpt.com", "/"),
        ("github.com", "/"),
    ]
    with ThreadPoolExecutor(max_workers=3) as pool:
        for line in pool.map(lambda item: head_test(port, *item), targets):
            print(line)
    print("HTTP 状态仅表示网络响应，未验证账号登录。")
    groups = process_report(port, mode)
    for name, values in groups.items():
        print(
            name
            + "  "
            + (
                f"{sum(values)}/{len(values)} 进程环境符合当前模式"
                if values
                else "未检测到运行中的进程"
            )
        )
    if any(False in v for v in groups.values()):
        print(
            "可能存在旧窗口或其他会话。请先保存工作并关闭该主机的远程窗口，必要时运行 Remote-SSH: Kill VS Code Server on Host…，再通过 Zeus 重新连接。"
        )


def serve(port, mode):
    check_listener(port)

    def terminate(*_):
        raise SystemExit(0)

    for sig in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, terminate)
    with scoped_env(
        Path.home(), os.environ["SHELL"], os.environ["SSH_CONNECTION"], port, mode
    ) as refresh:
        print("SOURCE_READY", flush=True)
        while True:
            if select.select([sys.stdin], [], [], 5)[0]:
                break
            check_listener(port)
            refresh()


if __name__ == "__main__":
    os.umask(0o077)
    try:
        action = sys.argv[1]
        mode = sys.argv[3]
        if mode not in APP_MODES or (
            mode == "off" and action in ("serve", "select", "check")
        ):
            raise ValueError("无效代理模式")
        if action == "select":
            print(choose_port(int(sys.argv[2]), mode))
        elif action == "status":
            port = int(sys.argv[2])
            if port and port not in ports(mode):
                raise ValueError("无效端口")
            if port:
                check_listener(port)
            groups = process_report(port, mode)
            print(json.dumps([port, [[sum(v), len(v)] for v in groups.values()]]))
        else:
            number = int(sys.argv[2])
            if number and number not in ports(mode):
                raise ValueError("无效端口")
            if action == "serve":
                serve(number, mode)
            elif action == "check":
                if not expected(os.environ, number, mode, "SSH"):
                    raise RuntimeError("请核对 Shell 启动文件和 SSH 连接复用。")
                print("ENV_OK")
            elif action == "diagnose":
                report(number, mode)
    except (ValueError, RuntimeError, OSError, subprocess.SubprocessError) as e:
        sys.exit("代理配置失败。" + str(e))
