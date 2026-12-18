"""Per-host optimization. All decisions remain local, except runtime cache preparation."""

import fcntl
import json
import os
import re
import shlex
import subprocess as sp
import tempfile
import time
from pathlib import Path

import code_settings
import proxy_local

HERE = Path(__file__).resolve().parent
TTL = 24 * 3600
LEGACY = "/var/cache/zeus-remote"
ERRORS = (
    ValueError,
    OSError,
    sp.SubprocessError,
    RuntimeError,
    IndexError,
    TypeError,
    KeyError,
    RecursionError,
)


def read(state):
    p = state / "adaptation.json"
    try:
        if not p.is_symlink():
            data = json.loads(p.read_bytes())
            if isinstance(data, dict):
                return data
    except (OSError, ValueError):
        pass
    return {}


def write(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        f.write(data)
    try:
        os.replace(f.name, path)
    finally:
        Path(f.name).unlink(missing_ok=True)


def save(state, data):
    write(
        state / "adaptation.json",
        json.dumps(data, ensure_ascii=False, indent=2).encode(),
    )


def mode(state):
    p = state / "ssh-compression"
    if p.is_file() and not p.is_symlink():
        try:
            value = p.read_bytes()
        except OSError:
            return None
        if value in (b"1", b"0"):
            return value == b"1"
    return None


def compression(state):
    manual = mode(state)
    if manual is not None:
        return manual
    return (
        not (state / "adapt-disabled").exists()
        and read(state).get("compression") is True
    )


def recommend(ms, kib):
    return kib is not None and (kib < 768 or (ms >= 80 and kib < 4096))


def valid_path(owner, path):
    return bool(
        isinstance(path, str)
        and re.fullmatch(
            r"/(?:var/cache|var/tmp|tmp|local|scratch|mnt/local)/zeus-[0-9]{1,10}-"
            + re.escape(owner[5:]),
            path,
        )
    )


def measure(session):
    def timed(command, timeout):
        start = time.monotonic()
        output = session.run(command, quiet=True, timeout=timeout)
        return time.monotonic() - start, output

    try:
        # Time a multiplexed round trip, not key or password entry. The sample
        # contains no user data and is intentionally hard to compress.
        rtt = min(timed("true", 4)[0] for _ in range(2))
        seconds, output = timed(
            "python3 -c 'import base64,os;print(base64.b64encode(os.urandom(98304)).decode())'",
            4,
        )
        if len(output.splitlines()[-1]) != 131072:
            return None, None
        return round(1000 * rtt, 1), round(128 / max(0.001, seconds - rtt))
    except ERRORS:
        return None, None


def query(session, request):
    source = (HERE / "adapt_remote.py").read_text()
    output = session.run(
        "python3 -I -B -c " + shlex.quote(source),
        data=json.dumps(request).encode(),
        quiet=True,
        timeout=12,
    )
    line = output.splitlines()[-1]
    if not line.startswith("ZEUS_PROBE=") or len(line) > 4096:
        raise ValueError()
    data = json.loads(line.split("=", 1)[1])
    if not isinstance(data, dict) or not re.fullmatch(
        "[a-f0-9]{20}", str(data.get("instance", ""))
    ):
        raise ValueError()
    for key in ["fs", "system", "arch", "disk"]:
        if key in data and not re.fullmatch("[a-zA-Z0-9_.+ -]{1,80}", data[key]):
            raise ValueError()
    return data


def report(state):
    d = read(state)
    if (state / "adapt-disabled").exists():
        return "自动适配已关闭。保留手动压缩选择、代理偏好、工程和远端文件。"
    if not d:
        return "连接主机或打开工作区时将自动检测。"
    records = []
    if d.get("notice"):
        records.append(d["notice"])
    if d.get("time"):
        records.append(
            time.strftime("%Y-%m-%d %H:%M", time.localtime(d["time"]))
            + "  ·  "
            + d.get("system", "Linux")
            + " "
            + d.get("arch", "")
            + ("  ·  容器" if d.get("container") else "")
            + "  ·  UID "
            + str(d.get("uid", "?"))
        )
    if d.get("ms") is not None:
        records.append(f"SSH 往返约 {d['ms']} ms  ·  下行约 {d['kib']} KiB/s")
    else:
        records.append("网络样本不足，保留原选择")
    records.append(
        "SSH 压缩"
        + ("开启" if compression(state) else "关闭")
        + ("（自动）" if mode(state) is None else "（手动）")
        + " · 新建连接生效"
    )
    if d.get("fs"):
        records.append(
            "家目录 "
            + d["fs"]
            + (f"  ·  小文件 {d['home_ms']} ms" if d.get("home_ms") is not None else "")
        )
    if d.get("owned"):
        records.append(
            f"程序缓存 {d['owned']}\n{d.get('disk', '本地盘')}  ·  小文件 {d.get('disk_ms', '—')} ms"
        )
    else:
        records.append(
            {
                "custom": "保留已有 VS Code 设置",
                "unavailable": "没有合适的高速盘，使用家目录",
                "home": "家目录速度正常，沿用原路径",
            }.get(d.get("reason"), "未调整 VS Code 路径")
        )
    if "server" in d:
        records.append(
            "VS Code Server "
            + ("已发现" if d["server"] else "待连接安装")
            + "  ·  Codex "
            + ("已安装" if d.get("codex") else "未检测到")
        )
    v = state / "process-check.txt"
    if v.is_file() and not v.is_symlink():
        records.append(v.read_text()[:360])
    return "\n".join(records)


def update(session, action="auto", settings=None):
    state = session.state
    if not state.is_dir():
        return None
    if settings is None:
        settings = Path.home() / "Library/Application Support/Code/User/settings.json"
    with (state / "adapt.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        disabled = state / "adapt-disabled"
        alias = session.alias
        # Existing Linux cache markers belong to the immutable profile, even after a rename.
        owner = "zeus-" + state.name
        prior = read(state)
        old_alias = prior.get("ssh_host", owner)
        owned = prior.get("owned")
        if owned and not (valid_path(owner, owned) or owned == LEGACY):
            raise ValueError("缓存记录无效")
        if action == "off":
            if owned and code_settings.get(settings, old_alias) == owned:
                code_settings.change(settings, old_alias, owned, None, state)
            write(disabled, b"1")
            save(state, {})
            return None
        if action == "force":
            disabled.unlink(missing_ok=True)
        if disabled.exists():
            return None
        try:
            actual = code_settings.get(settings, alias)
            if owned and old_alias != alias:
                if code_settings.get(settings, old_alias) == owned:
                    destination = alias if actual is None else None
                    code_settings.change(settings, old_alias, owned, None, state, move_to=destination)
                    if destination:
                        actual = owned
                    else:
                        owned = None
                else:
                    owned = None
                prior["ssh_host"] = alias
                if not owned:
                    prior.pop("owned", None)
                save(state, prior)
        except (ValueError, OSError, RecursionError):
            prior["notice"] = "无法安全编辑 VS Code 设置，已保留原文件。"
            save(state, prior)
            return None
        custom = actual != owned or (
            prior.get("reason") == "custom" and not actual and action != "force"
        )
        quick = (
            action != "force"
            and 0 <= time.time() - prior.get("time", 0) < TTL
            and not prior.get("notice")
        )
        req = {
            "alias": owner,
            "previous": None if custom else owned,
            "instance": prior.get("instance") if quick else None,
            "custom": custom,
        }
        try:
            response = query(session, req)
            selected = response.get("cache")
            if selected and not (
                valid_path(owner, selected) or (owned == selected == LEGACY)
            ):
                raise ValueError("主机建议路径无效")
            if custom and selected:
                raise ValueError()
            if type(response.get("uid")) != int or response.get("reason") not in (
                "home",
                "cache",
                "custom",
                "unavailable",
            ):
                raise ValueError()
            for field in ("home_ms", "disk_ms"):
                if field in response and (
                    type(response[field]) not in (int, float)
                    or not 0 <= response[field] < 60000
                ):
                    raise ValueError()
        except ERRORS:
            # Do not let a transient failure redirect user data into a missing cache.
            if owned and actual == owned:
                code_settings.change(settings, alias, owned, None, state)
                prior.pop("owned", None)
            prior["notice"] = (
                "检测未完成，已保留 SSH 连接。请检查 Python 3.9+、磁盘和权限。"
            )
            save(state, prior)
            return None
        reuse = quick and response["instance"] == prior.get("instance")
        result = {
            k: response[k]
            for k in [
                "system",
                "fs",
                "uid",
                "arch",
                "instance",
                "reason",
                "home_ms",
                "disk_ms",
                "disk",
                "server",
                "codex",
                "container",
            ]
            if k in response
        }
        if response.get("quick"):
            for k in ("home_ms", "disk_ms", "reason"):
                if k in prior:
                    result[k] = prior[k]
        if reuse:
            ms, kib = prior.get("ms"), prior.get("kib")
        else:
            ms, kib = measure(session)
        result.update(
            ssh_host=alias,
            time=prior["time"] if reuse else int(time.time()),
            ms=ms,
            kib=kib,
            compression=recommend(ms, kib)
            if ms is not None
            else prior.get("compression", False),
        )
        if not custom and selected != actual:
            code_settings.change(settings, alias, actual, selected, state)
        if selected:
            result["owned"] = selected
        if prior.get("instance") != result["instance"]:
            (state / "process-check.txt").unlink(missing_ok=True)
        save(state, result)
        return selected


def auto(session):
    try:
        return update(session)
    except ERRORS:
        # Optimizations are optional. An inaccessible or read-only settings file
        # must not stop a standard SSH connection.
        return None


def verify(session):
    if (session.state / "adapt-disabled").exists() or not session.control("check"):
        return
    mode = os.environ.get("ZEUS_PROXY_MODE", "off")
    active_port = int(os.environ.get("ZEUS_ACTIVE_PROXY_PORT", "0"))
    lines = session.run(
        proxy_local.command("status", active_port, mode), quiet=True, timeout=10
    ).splitlines()
    port, groups = json.loads(lines[-1])
    if type(port) != int or port != active_port:
        return
    if (
        not isinstance(groups, list)
        or len(groups) != 4
        or any(not isinstance(g, list) or len(g) != 2 for g in groups)
    ):
        return
    if any(type(n) != int or not 0 <= n <= 100000 for g in groups for n in g):
        return
    summary = "  ·  ".join(
        name + " " + (f"{ok}/{count}" if count else "未运行")
        for name, (ok, count) in zip(["服务", "扩展宿主", "Codex", "Claude Code"], groups)
    )
    route = f"端口 {port}" if port else "未使用 Zeus 代理"
    write(
        session.state / "process-check.txt",
        (
            time.strftime("%m-%d %H:%M") + "  " + route + " · 环境匹配\n" + summary
        ).encode(),
    )
