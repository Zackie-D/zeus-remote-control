"""A proxy lease follows one SSH master, not the lifetime of an editor window."""

import contextlib
import os
import select
import shlex
import socket
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

from app_routes import APP_MODES, ports

SOURCE = Path(__file__).with_name("proxy_remote.py")


def command(verb, port=0, mode=None):
    mode = os.environ.get("ZEUS_PROXY_MODE", "ai") if mode is None else mode
    if mode not in APP_MODES or verb not in (
        "select",
        "check",
        "serve",
        "diagnose",
        "status",
    ):
        raise ValueError("无效代理模式或命令")
    # One self-contained remote program, without any remote Python package install.
    source = "\n".join(
        SOURCE.with_name(filename).read_text()
        for filename in ("code_settings.py", "app_routes.py", SOURCE.name)
    )
    return "python3 -IBu -c " + shlex.quote(source) + f" {verb} {int(port)} {mode}"


def check_proxy(port):
    if not 1 <= port <= 65535:
        raise ValueError("代理端口须在 1 至 65535 之间。")
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=7) as conn:
            conn.sendall(
                b"CONNECT github.com:443 HTTP/1.1\r\nHost: github.com:443\r\n\r\n"
            )
            response = conn.makefile("rb").readline(1024).split()
            if len(response) < 2 or response[1] != b"200":
                raise RuntimeError(
                    f"Mac 端口 {port} 未通过 HTTP CONNECT 检查。请选择 HTTP 或混合代理端口。"
                )
    except OSError:
        raise RuntimeError(
            f"无法使用 Mac 回环端口 {port}。请检查代理是否已启动。"
        ) from None


def copy_connection(front, port):
    try:
        with front, socket.create_connection(("127.0.0.1", port), timeout=8) as back:
            front.settimeout(60)
            back.settimeout(60)
            sides = {front: back, back: front}
            while sides:
                readable = select.select(list(sides), [], [], 900)[0]
                if not readable:
                    return
                for sock in readable:
                    data = sock.recv(65536)
                    if data:
                        sides[sock].sendall(data)
                    else:
                        sides.pop(sock).shutdown(socket.SHUT_WR)
    except OSError:
        return


def relay(listener, mac_port, done):
    listener.listen(64)
    listener.settimeout(0.5)
    while not done.is_set():
        try:
            conn, _ = listener.accept()
        except socket.timeout:
            continue
        except OSError:
            break
        threading.Thread(
            target=copy_connection, args=(conn, mac_port), daemon=True
        ).start()


def mux(session, action, spec):
    result = subprocess.run(
        session.base + ["-O", action, "-R", spec, session.alias],
        check=False,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        timeout=3 if action == "cancel" else 10,
    )
    if result.returncode and action == "forward":
        raise RuntimeError("SSH 拒绝反向转发，请检查远端转发权限或稍后重试。")
    if result.returncode and action == "cancel" and session.control("check"):
        raise RuntimeError("未能撤销 SSH 转发。Mac 代理已断开，请检查主机连接。")


class PendingForward:
    """Serialize revocation between the EOF monitor and the normal cleanup path."""

    def __init__(self):
        self.lock = threading.Lock()
        self.cancel = None
        self.closed = False

    def callback(self, action):
        with self.lock:
            if self.closed:
                action()
                raise InterruptedError("已取消建立代理。")
            self.cancel = action

    def close(self):
        with self.lock:
            self.closed = True
            if self.cancel is not None:
                self.cancel()
                self.cancel = None


@contextlib.contextmanager
def owner_timeout(owner, timeout=12):
    """Revoke the owned forward even if the driver is blocked during startup."""
    finished = threading.Event()
    pending = PendingForward()

    def monitor():
        while not finished.is_set():
            if not select.select([owner], [], [], 0.2)[0]:
                continue
            # The GUI has already gone. Only expire this helper, never its group.
            deadline = threading.Timer(timeout, os._exit, args=(1,))
            deadline.daemon = True
            deadline.start()
            try:
                # Let normal EOF cleanup finish first. Fall back to cancellation
                # here when the driver is still busy with setup or diagnostics.
                if not finished.wait(min(1, timeout / 2)):
                    with contextlib.suppress(
                        OSError, RuntimeError, subprocess.SubprocessError
                    ):
                        pending.close()
                    finished.wait()
            finally:
                deadline.cancel()
            return

    threading.Thread(target=monitor, daemon=True).start()
    try:
        yield pending
    finally:
        try:
            pending.close()
        finally:
            finished.set()


@contextlib.contextmanager
def lease(session, mac_port, preferred=0, *, owner=None, pending=None):
    check_proxy(mac_port)
    # Force an authenticated multiplexed master before allocation. Never trust a
    # listener just because its port number or an HTTP response looks right.
    selected = session.run(command("select", preferred)).splitlines()[-1]
    if (
        not selected.isdigit()
        or int(selected) not in ports(os.environ.get("ZEUS_PROXY_MODE", "ai"))
        or not session.control("check")
    ):
        raise RuntimeError("没有可用的 SSH 复用连接，请先连接主机。")
    port = int(selected)
    done = threading.Event()
    with socket.socket() as gate:
        # Keep the Mac relay closed until the remote listener is verified loopback-only.
        gate.bind(("127.0.0.1", 0))
        spec = f"127.0.0.1:{port}:127.0.0.1:{gate.getsockname()[1]}"
        if owner is not None and select.select([owner], [], [], 0)[0]:
            raise InterruptedError("已取消建立代理。")
        pending = pending or PendingForward()
        mux(session, "forward", spec)
        pending.callback(lambda: mux(session, "cancel", spec))
        child = None
        try:
            child = subprocess.Popen(
                session.base
                + [
                    "-T",
                    "-oBatchMode=yes",
                    "-oControlMaster=no",
                    session.alias,
                    command("serve", port),
                ],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
            )
            readers = [child.stdout] + ([owner] if owner is not None else [])
            ready = select.select(readers, [], [], 30)[0]
            if owner is not None and owner in ready:
                raise InterruptedError("已取消建立代理。")
            if (
                child.stdout not in ready
                or child.stdout.readline().strip() != b"SOURCE_READY"
            ):
                raise RuntimeError("未能安全配置代理。请检查远端设置、扩展目录和权限。")
            threading.Thread(
                target=relay, args=(gate, mac_port, done), daemon=True
            ).start()
            if (
                session.run(command("check", port), quiet=True).splitlines()[-1]
                != "ENV_OK"
            ):
                raise RuntimeError("SSH 环境与分流模式不符，请清理旧会话后重连。")
            yield port, child
        finally:
            done.set()
            try:
                if child is not None:
                    child.stdin.close()
                    try:
                        child.wait(timeout=6)
                    except subprocess.TimeoutExpired:
                        child.terminate()
                        try:
                            child.wait(timeout=1)
                        except subprocess.TimeoutExpired:
                            child.kill()
                            child.wait(timeout=1)
                    finally:
                        child.stdout.close()
                    if child.returncode and sys.exc_info()[0] is None:
                        raise RuntimeError("远端代理未正常退出，请检查远端启动文件。")
            finally:
                pending.close()


def maintain(session):
    with owner_timeout(sys.stdin) as pending:
        return _maintain(session, pending)


def _maintain(session, pending):
    port = int(os.environ["ZEUS_PROXY_PORT"])
    state = Path(os.environ["ZEUS_STATE"]) / "proxy-port"
    try:
        preferred = int(state.read_text())
    except (OSError, ValueError):
        preferred = 0
    with lease(session, port, preferred, owner=sys.stdin, pending=pending) as (
        remote,
        child,
    ):
        # Remember a fallback per host so a later reconnect need not move existing editors.
        with tempfile.NamedTemporaryFile(dir=state.parent, delete=False) as hint:
            hint.write(str(remote).encode("ascii"))
        os.replace(hint.name, state)
        import adapt

        # This master is now authenticated. Reuse it for first-run detection.
        if not (session.state / "adaptation.json").is_file():
            adapt.auto(session)
        print(f"ZEUS_PORT={remote}", flush=True)
        print("ZEUS_READY", flush=True)
        check_at = time.monotonic() + 15
        while not select.select([sys.stdin], [], [], 1)[0]:
            if child.poll() is not None:
                raise RuntimeError("SSH 通道已断开，请重连主机。")
            if time.monotonic() >= check_at:
                try:
                    with socket.create_connection(("127.0.0.1", port), timeout=3):
                        pass
                except OSError:
                    raise RuntimeError(
                        f"Mac 代理端口 {port} 已关闭，请恢复后重新连接。"
                    ) from None
                check_at = time.monotonic() + 15


def diagnose(session, port):
    print(session.run(command("diagnose", int(port)), timeout=45))
