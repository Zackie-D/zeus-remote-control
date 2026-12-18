"""Local SSH session manager. Operates on one immutable profile per invocation."""

import base64
import json
import os
from pathlib import Path
import re
import select
import shlex
import subprocess as sp
import sys
import time

RES = Path(__file__).resolve().parent
# -I suppresses user site packages and the current working directory.
sys.path.insert(0, str(RES))
import adapt

REMOTE = "~/.local/share/zeus-remote"
SSH = "/usr/bin/ssh"
UNITS = {
    "display": "zeus-remote-display.service",
    "mujoco": "zeus-remote-mujoco.service",
    "moonlight": "zeus-remote-sunshine.service",
}
OVERVIEW = """
import json, os, pathlib, subprocess
def query(args):
    try: return subprocess.check_output(args,timeout=3,stderr=subprocess.DEVNULL,text=True).strip()
    except (OSError,subprocess.SubprocessError): return ''
base=pathlib.Path.home()/'zeus'
projects=sorted(p.name for p in base.iterdir() if p.is_dir() and not p.is_symlink() and not p.name.startswith('.') and p.name.isprintable()) if base.is_dir() else []
gpu=query(['nvidia-smi','--query-gpu=memory.free,memory.total','--format=csv,noheader,nounits']).splitlines()
print(json.dumps(dict(ip=os.getenv('SSH_CONNECTION','').split()[2],projects=projects,gpu=[int(x.strip()) for x in gpu[0].split(',') if x.strip().isdigit()] if gpu else [],nvidia=bool(query(['which','nvidia-ctk'])),desktop=query(['systemctl','--user','is-active','zeus-remote-display.service'])=='active')))
"""
DIAGNOSTICS = """
printf 'Ubuntu   '; hostname
printf '项目目录   '; echo "$HOME/zeus"
if command -v nvidia-smi >/dev/null; then nvidia-smi --query-gpu=name,memory.free,memory.total --format=csv,noheader; fi
printf 'Docker   '; docker version --format '{{.Server.Version}}' 2>/dev/null || echo '未安装或无权限'
printf '桌面   '; systemctl --user is-active zeus-remote-display.service 2>/dev/null || :
printf '代理   '; if test -n "$ZEUS_PROXY_URL"; then echo "Zeus 会话已启用"; else echo "未启用"; fi
printf 'NVIDIA 运行时   '; docker info --format '{{json .Runtimes}}' 2>/dev/null | grep -q '"nvidia"' && echo '已注册' || echo '未注册'
if test -x ~/miniforge3/bin/conda; then ~/miniforge3/bin/conda env list; fi
"""


def fail(message):
    raise RuntimeError(message)


def ready():
    print("ZEUS_READY", flush=True)


class Session:
    def __init__(self, alias, config, host_id):
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,62}", alias):
            fail("SSH Host 无效，请重新选择。")
        if not re.fullmatch(r"[a-f0-9]{12}", host_id):
            fail("主机标识无效，请重新选择。")
        self.alias = alias
        self.base = [SSH, "-F", str(config)]
        self.state = (
            Path.home() / "Library/Application Support/Zeus Remote/hosts" / host_id
        )
        if adapt.compression(self.state):
            self.base.append("-oCompression=yes")
        self.code = Path(
            os.environ.get(
                "ZEUS_CODE",
                "/Applications/Visual Studio Code.app/Contents/Resources/app/bin/code",
            )
        )

    def run(self, command, *, data=None, quiet=False, timeout=60):
        args = self.base + ["-T"]
        if quiet:
            args += [
                "-oBatchMode=yes",
                "-oStrictHostKeyChecking=yes",
                "-oControlMaster=no",
                "-oConnectTimeout=4",
            ]
        args.extend([self.alias, command])
        return (
            sp.run(
                args,
                check=True,
                input=data,
                stdin=sp.DEVNULL if data is None else None,
                stdout=sp.PIPE,
                timeout=timeout,
            )
            .stdout.decode()
            .strip()
        )

    def control(self, op):
        return (
            sp.run(
                self.base + ["-O", op, self.alias],
                stdout=sp.DEVNULL,
                stderr=sp.DEVNULL,
                timeout=6,
            ).returncode
            == 0
        )

    def connect(self):
        lines = self.run(
            'mkdir -p "$HOME/zeus" && printf "%s\\n" "$HOME/zeus"'
        ).splitlines()
        if (
            not lines
            or not lines[-1].startswith("/")
            or not lines[-1].endswith("/zeus")
        ):
            fail("未能建立 ~/zeus，请核对登录账号及写入权限。")
        return lines[-1]

    def configure_code(self):
        if not self.code.is_file():
            fail("未找到 Visual Studio Code。请安装到“应用程序”后重试。")
        ext = "ms-vscode-remote.remote-ssh"
        installed = (
            sp.check_output(
                [str(self.code), "--list-extensions"], text=True, timeout=45
            )
            .lower()
            .splitlines()
        )
        if ext not in installed:
            sp.run(
                [str(self.code), "--install-extension", ext], check=True, timeout=240
            )
            if (
                ext
                not in sp.check_output(
                    [str(self.code), "--list-extensions"], text=True, timeout=45
                )
                .lower()
                .splitlines()
            ):
                fail("请在 VS Code 中确认 Remote - SSH 已启用。")

    def open_code(self, project=""):
        # A project under ~/zeus is a one-off selection, not a new default.
        preference = self.state / "workspace-path"
        remember = project.startswith("/") or project == "~/zeus"
        if not project and preference.is_file() and not preference.is_symlink():
            saved = preference.read_text(encoding="utf-8")
            if saved.startswith("/"):
                project = saved
        if project.startswith("/"):
            if not project.isprintable() or ".." in Path(project).parts:
                fail("请使用远程绝对路径。")
            root = project
            quoted = shlex.quote(root)
            probe = self.run(
                f"if test -d {quoted} && test -x {quoted} && test -r {quoted}; "
                "then echo ZEUS_DIRECTORY_OK; fi"
            )
            if probe.splitlines()[-1:] != ["ZEUS_DIRECTORY_OK"]:
                fail("远端目录不存在或无法访问，请检查路径或选择「更改工作区路径」。")
        else:
            if project == "~/zeus":
                project = ""
            if project and (
                project.startswith(".") or "/" in project or not project.isprintable()
            ):
                fail("工程目录无效。")
            root = self.connect()
            if project:
                root += "/" + project
        adapt.auto(self)
        self.configure_code()
        sp.run(
            [
                str(self.code),
                "--new-window",
                "--remote",
                "ssh-remote+" + self.alias,
                root,
            ],
            check=True,
            timeout=60,
        )
        if remember:
            try:
                if project:
                    adapt.write(preference, project.encode("utf-8"))
                else:
                    preference.unlink(missing_ok=True)
            except OSError:
                fail("已请求 VS Code 打开目录，但无法保存该主机的工作区设置。")

    def deploy(self, full=False):
        # Transfer only files bundled with this application, without any credentials.
        payload = {"sync/files14.py": (RES / "sync/zeusfiles14.py").read_bytes()}
        if full:
            for p in (RES / "remote").rglob("*"):
                if p.is_file() and not p.is_symlink():
                    payload[str(p.relative_to(RES / "remote"))] = p.read_bytes()
        if any(b.startswith(b"%TSD-") for b in payload.values()):
            fail("发现受保护文件，已停止安装。")
        raw = json.dumps(
            {k: base64.b64encode(v).decode() for k, v in payload.items()}
        ).encode()
        installer = (RES / "install_remote.py").read_text()
        self.run("python3 -c " + shlex.quote(installer), data=raw, timeout=90)

    def terminal(self, action, kind):
        if action == "shell":
            command = 'cd "$HOME/zeus" 2>/dev/null || cd; if test -x ~/.local/share/zeus-remote/bin/shell; then exec ~/.local/share/zeus-remote/bin/shell; else exec "$SHELL" -l; fi'
            os.execv(SSH, self.base + ["-tt", self.alias, command])
        if action == "bootstrap":
            print(
                "正在检查 Ubuntu 并安装开发工具。管理员密码仅由远端 sudo 读取。",
                flush=True,
            )
            script = (RES / "packages.sh").read_text()
            sp.run(
                self.base
                + [
                    "-tt",
                    self.alias,
                    "bash -c " + shlex.quote(script) + " zeus " + kind,
                ],
                check=True,
            )
            self.deploy(True)
            sp.run(
                self.base
                + ["-tt", self.alias, "bash " + REMOTE + "/configure.sh " + kind],
                check=True,
            )
            print("开发环境已就绪，正在打开远程工作区。", flush=True)
            self.open_code()
        elif action == "conda":
            self.deploy(True)
            sp.run(
                self.base + ["-tt", self.alias, "bash " + REMOTE + "/miniforge.sh"],
                check=True,
            )
        elif action == "gpu":
            sp.run(
                self.base
                + [
                    "-tt",
                    self.alias,
                    "nvidia-smi && docker info --format '{{json .Runtimes}}' && docker run --rm --pull=never --gpus all zeus-check:local",
                ],
                check=True,
            )
        else:
            fail("未知终端操作")

    def tunnel(self, action):
        uid = self.run("id -u").splitlines()[-1]
        if not uid.isdigit():
            fail("无法识别远程 UID")
        if action in ("native", "display"):
            directory, port = (
                ("zeus-remote-gnome", 15970)
                if action == "native"
                else ("zeus-remote-vnc", 15972)
            )
            spec = f"127.0.0.1:{port}:/run/user/{uid}/{directory}/rfb"
        elif action == "mujoco":
            port = 18080
            spec = "127.0.0.1:18080:127.0.0.1:18080"
        else:
            fail("无效的隧道")
        # Dedicated connection, never borrow or close another process's forwarding.
        args = self.base + [
            "-T",
            "-S",
            "none",
            "-oControlMaster=no",
            "-oExitOnForwardFailure=yes",
            "-L",
            spec,
            self.alias,
        ]
        if action == "native":
            os.execv(SSH, args + ["exec " + REMOTE + "/bin/zeus-gnome"])
        if action == "display":
            pin = sys.stdin.buffer.readline()
            if not re.fullmatch(rb"[A-Za-z0-9]{8}\n", pin):
                fail("临时口令无效")
            self.run(REMOTE + "/bin/zeus-desktop start", data=pin)
        stop = False
        proc = sp.Popen(
            args + ["echo ZEUS_TUNNEL; cat >/dev/null"], stdin=sp.PIPE, stdout=sp.PIPE
        )
        try:
            if proc.stdout.readline().strip() != b"ZEUS_TUNNEL":
                fail("隧道未建立，检查端口占用和 SSH 转发权限。")
            if action == "mujoco":
                stop = self.start_service(action)
                for _ in range(35):
                    if (
                        sp.run(
                            [
                                "/usr/bin/curl",
                                "--noproxy",
                                "*",
                                "-fs",
                                "--max-time",
                                "1",
                                "http://127.0.0.1:18080/",
                            ],
                            stdout=sp.DEVNULL,
                        ).returncode
                        == 0
                    ):
                        break
                    time.sleep(0.45)
                else:
                    fail("MuJoCo 尚未就绪，请检查环境和服务日志。")
            ready()
            while not select.select([sys.stdin], [], [], 1)[0]:
                if proc.poll() is not None:
                    fail("SSH 隧道已断开。")
        finally:
            proc.stdin.close()
            try:
                proc.wait(timeout=4)
            except sp.TimeoutExpired:
                proc.terminate()
            if stop:
                self.run("systemctl --user stop " + UNITS[action], quiet=True)

    def start_service(self, action):
        unit = UNITS[action]
        return (
            self.run(
                f"if systemctl --user is-active --quiet {unit}; then echo existing; else systemctl --user start {unit} && echo owned; fi"
            )
            == "owned"
        )

    def moonlight(self):
        binary = "/Applications/Moonlight.app/Contents/MacOS/Moonlight"
        if not Path(binary).is_file():
            fail("请先安装 Moonlight 并与 Sunshine 配对。")
        addr = self.run('printf "%s" "$SSH_CONNECTION"').split()[-2]
        stop = self.start_service("moonlight")
        try:
            time.sleep(2)
            ready()
            sp.run(
                [
                    binary,
                    "stream",
                    addr,
                    "Desktop",
                    "--1440",
                    "--fps",
                    "60",
                    "--bitrate",
                    "35000",
                    "--video-codec",
                    "HEVC",
                    "--display-mode",
                    "windowed",
                    "--absolute-mouse",
                    "--no-hdr",
                ],
                check=True,
            )
        finally:
            if stop:
                self.run("systemctl --user stop " + UNITS["moonlight"], quiet=True)

    def sync_extensions(self):
        self.configure_code()
        self.deploy(True)
        cache = adapt.auto(self)
        runtime = (
            "ZEUS_CODE_ROOT=" + shlex.quote(cache + "/.vscode-server") + " "
            if cache
            else ""
        )
        profile = dict(
            line.lower().rsplit("@", 1)
            for line in sp.check_output(
                [str(self.code), "--list-extensions", "--show-versions"], text=True
            ).splitlines()
            if "@" in line
        )
        chosen = {}
        for ext in json.loads(
            (Path.home() / ".vscode/extensions/extensions.json").read_bytes()
        ):
            name = ext["identifier"]["id"].lower()
            if profile.get(name) != ext["version"]:
                continue
            path = Path(ext["location"]["path"]) / "package.json"
            if not path.is_file():
                continue
            meta = json.loads(path.read_bytes())
            if meta.get("extensionKind") == ["ui"]:
                continue
            if (
                meta.get("main")
                or meta.get("browser")
                or name in ["ms-azuretools.vscode-docker", "ms-toolsai.jupyter-keymap"]
            ):
                chosen[name] = profile[name]
        print(
            self.run(
                runtime + "python3 " + REMOTE + "/zeus-sync.py",
                data=json.dumps(chosen).encode(),
                timeout=2400,
            )
        )


def main(action, *args):
    session = Session(
        os.environ["ZEUS_HOST"], os.environ["ZEUS_SSH_CONFIG"], os.environ["ZEUS_HOST_ID"]
    )
    if action == "overview":
        print(
            session.run("python3 -c " + shlex.quote(OVERVIEW), quiet=True, timeout=15)
        )
    elif action == "check":
        print(session.run(DIAGNOSTICS))
    elif action == "connect":
        session.connect()
        adapt.auto(session)
    elif action in ("autoForce", "autoOff", "autoReport", "detachCache"):
        if action == "autoForce":
            session.connect()
            adapt.update(session, "force")
        elif action in ("autoOff", "detachCache"):
            adapt.update(session, "off")
        print(adapt.report(session.state))
    elif action == "verifyCode":
        adapt.verify(session)
    elif action == "disconnect":
        session.control("stop")
    elif action == "code":
        session.open_code(*args)
    elif action == "terminal":
        if (
            args[0] == "shell"
            and not (session.state / "adaptation.json").exists()
            and not (session.state / "adapt-disabled").exists()
        ):
            session.run("true")
            adapt.auto(session)
        session.terminal(*args)
    elif action == "repos":
        if args[0] in ("preview", "bind"):
            session.connect()
            session.deploy()
        os.execv(sys.executable, [sys.executable, str(RES / "sync/client.py"), *args])
    elif action in ("proxy", "diagnose"):
        import proxy_local as proxy

        if action == "proxy":
            proxy.maintain(session)
        else:
            proxy.diagnose(session, *args)
    elif action in ("native", "display", "mujoco"):
        session.tunnel(action)
    elif action == "stop":
        session.run(REMOTE + "/bin/zeus-desktop stop")
    elif action == "moonlight":
        session.moonlight()
    elif action == "sync":
        session.sync_extensions()
    else:
        fail("未知操作")


if __name__ == "__main__":
    try:
        main(*sys.argv[1:])
    except sp.CalledProcessError as exc:
        sys.exit("命令没有完成，请检查上方提示。退出码 " + str(exc.returncode))
    except adapt.ERRORS as exc:
        sys.exit("操作超时" if isinstance(exc, sp.TimeoutExpired) else str(exc))
