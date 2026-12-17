import os, sys, json, re, uuid, subprocess, fcntl, time
from pathlib import Path
import zeusfiles14 as f

os.umask(0o077)
HOME = Path.home()
ROOT = HOME / "zeus"
BASE = Path(os.environ.get("ZEUS_STATE", Path(__file__).resolve().parent))
REG = BASE / "projects.json"
PL = BASE / "plans"
LABEL = {
    "push": "Mac → Ubuntu",
    "pull": "Ubuntu → Mac",
    "both": "双向同步",
    "new": "首次复制到 Ubuntu",
}


def dump(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True)


def put(path, obj):
    tmp = path.with_name(".tmp-" + uuid.uuid4().hex)
    tmp.write_text(dump(obj))
    os.replace(tmp, path)


def receive():
    raw = conn.stdout.readline()
    if not raw:
        raise ValueError("SSH 连接中断，请检查 Ubuntu 和网络。")
    msg = json.loads(raw)
    if "error" in msg:
        raise ValueError(msg["error"])
    return msg["value"]


def wire(*a):
    conn.stdin.write((dump(a) + "\n").encode())
    conn.stdin.flush()


def R(*a):
    wire(*a)
    return receive()


def emit(title, body, **kw):
    print(dump(dict(title=title, body=body, **kw)))


def planning(mode, project):
    reg = json.loads(REG.read_text())
    new = mode == "new"
    if new or mode == "bind":
        chosen = Path(project).resolve()
        if (
            not chosen.is_dir()
            or ROOT.resolve() not in chosen.parents
            or chosen.name.startswith(".")
        ):
            raise ValueError("请选择 Mac 的 ~/zeus 下面一个具体工程，支持多层目录。")
        name = chosen.name
        rel = str(chosen.relative_to(ROOT.resolve()))
        if any(p.startswith(".") for p in Path(rel).parts):
            raise ValueError("请选择普通工程目录。")
        for item in reg.values():
            loc = (ROOT / item).resolve()
            if chosen == loc or loc in chosen.parents or chosen in loc.parents:
                raise ValueError("该目录已同步或与已绑定目录重叠，请从工程菜单选择。")
        if name.casefold() in {i.casefold() for i in reg}:
            raise ValueError("目标名称已绑定，请另选工程。")
    else:
        name = project
        if name not in reg or mode not in LABEL:
            raise ValueError("未知工程或同步方向。")
        rel = reg[name]
    if len(name.encode()) > 200 or name.startswith("-") or not name.isprintable():
        raise ValueError("工程名不支持")
    f.ROOTS[name] = ROOT / rel
    R("select", name)
    if new and R("exists", name):
        raise ValueError("Ubuntu 上已有同名目录，未覆盖。请选择其他工程或先核对路径。")
    m = f.info(name)
    a = m["files"]
    u = m["ref"]
    n = (
        dict(
            files={},
            ref=[u[0], ""],
            dirs=[],
            sizes={},
            meta={},
            tree=[],
            msizes={},
            refs={},
            stash=[],
            stage={},
            deleted=[],
        )
        if new
        else R("info", name)
    )
    if mode == "bind":
        if bool(u[0]) != bool(n["ref"][0]):
            raise ValueError("两端仓库类型不同，未绑定。")
        common = {
            p: h
            for p, h in a.items()
            if not h.startswith("!") and n["files"].get(p) == h
        }
        put(BASE / "bases" / name, common)
        reg[name] = rel
        put(REG, reg)
        emit(
            "绑定完成",
            name + " 已登记。未传输工程文件，请从工程同步菜单选择方向。",
            added=name,
        )
        return
    b = n["files"]
    v = n["ref"]
    dirs = (
        ["push", "pull"] if mode == "both" else ["pull" if mode == "pull" else "push"]
    )
    if u[0] != v[0] and (mode == "both" or not u[0] or not v[0]):
        raise ValueError(
            "分支不一致。双向传输前请切到同名分支；也可选择单向同步，先核对目标分支。"
        )
    ff = ""
    meta = {"changed": [], "removed": [], "count": 0}
    sides = {"push": (m, n), "pull": (n, m)}
    if u != v:
        for d in dirs:
            src, dst = sides[d]
            tip = src["ref"]
            if not tip[1]:
                continue
            old = dst["refs"].get("refs/heads/" + tip[0], "")
            data = (
                f.manifest(name, old, tip)
                if d == "push"
                else R("manifest", name, old, tip)
            )
            if data is not None:
                if dst["ref"][0] != tip[0] and dst["ref"][1]:
                    actual = (
                        f.switchdiff(name, dst["ref"][1], tip)
                        if d == "push"
                        else R("switchdiff", name, dst["ref"][1], tip)
                    )
                    if actual is None:
                        raise ValueError(
                            "来源缺少当前目标分支的提交，无法预览切换。请先在两端切到同一分支。"
                        )
                    data.update(actual)
                ff = d
                meta = data
                break
        if not ff:
            raise ValueError(
                "所选方向无法快进，未强制覆盖分支。请先处理目标端较新的提交或分叉。"
            )
        if not new and (R("dirty", name) if ff == "push" else f.dirty(name)):
            raise ValueError(
                "目标端有未提交的 Git 改动，已停止。请先在目标端提交或用 git stash 保存。"
            )
    basefile = BASE / "bases" / name
    base = json.loads(basefile.read_text()) if basefile.exists() and not new else {}
    issues = []
    changes = []
    over = []
    skipped = 0
    gitops = {}
    remove = []
    mk = {}
    touched = set(meta["changed"])
    deleted = set(meta["removed"])
    paths = set(a) | set(b)
    import unicodedata

    bothpaths = paths | set(m["dirs"]) | set(n["dirs"])
    if len(set(unicodedata.normalize("NFC", x).casefold() for x in bothpaths)) != len(
        bothpaths
    ):
        raise ValueError("两端有仅大小写或 Unicode 规范化不同的路径，请先处理。")
    if (set(a) & set(n["dirs"])) or (set(b) & set(m["dirs"])):
        raise ValueError("同一路径既是目录也是文件，已停止。")
    if ff:
        src, dst = sides[ff]
        for path in touched:
            if path in dst["files"] and (
                src["files"].get(path, "").startswith("!")
                or dst["files"][path].startswith("!")
            ):
                raise ValueError("Git 快进涉及不可读文件，已停止 " + path)
    # A checkout can create a file that is locally deleted on the source.
    paths.update(touched)
    unsafe = set()
    for path in sorted(paths):
        x = a.get(path)
        y = b.get(path)
        z = base.get(path)
        if any(k and k.startswith("!") for k in (x, y)):
            issues.append(
                "跳过 "
                + path
                + "  "
                + next(k[1:] for k in (x, y) if k and k.startswith("!"))
            )
            unsafe.add(path)
            continue
        if x == y and path not in touched:
            continue
        if (
            path in touched
            and path not in deleted
            and not sides[ff][0]["files"].get(path)
        ):
            source = sides[ff][0]
            if (
                path in source["deleted"]
                or source["stage"].get(path, [""])[0] == "000000"
            ):
                remove.append([ff, path])
            continue
        if path in deleted:
            if sides[ff][0]["files"].get(path):
                changes.append([ff, path])
            continue
        if path in touched:
            direction = ff
        elif mode in ("push", "new"):
            direction = "push"
        elif mode == "pull":
            direction = "pull"
        elif z and (not x or not y):
            direction = "push" if not x else "pull"
            if (x or y) != z:
                issues.append("删除与编辑冲突 " + path)
                unsafe.add(path)
                continue
        elif x == z:
            direction = "pull"
        elif y == z:
            direction = "push"
        else:
            issues.append("工作区冲突 " + path)
            unsafe.add(path)
            continue
        source, dest = sides[direction]
        src = source["files"].get(path)
        dst = dest["files"].get(path)
        if not src:
            if (
                path in source["deleted"]
                or source["stage"].get(path, [""])[0] == "000000"
            ):
                if z and dst != z:
                    issues.append("目标已修改，跳过删除 " + path)
                    unsafe.add(path)
                else:
                    remove.append([direction, path])
            elif mode != "both" or z:
                skipped += 1
            continue
        if path in dest["stage"] and path not in source["stage"] and mode != "both":
            issues.append("目标已有暂存记录，保留其暂存内容 " + path)
        if dst and dst != z and path not in touched:
            over.append(path)
        changes.append([direction, path])
    for d in dirs:
        src, dst = sides[d]
        mk[d] = sorted(set(src["dirs"]) - set(dst["dirs"]))
        if not src["ref"][0]:
            continue
        refs = []
        stages = {}
        for key, oid in src["refs"].items():
            if (
                key == "refs/heads/" + src["ref"][0]
                or key == "refs/heads/" + dst["ref"][0]
            ):
                continue
            other = dst["refs"].get(key)
            if other == oid:
                continue
            if other:
                if key.startswith("refs/tags/"):
                    issues.append("保留目标端同名标签 " + key)
                    continue
                ok = (
                    f.ancestor(name, other, oid)
                    if d == "push"
                    else R("ancestor", name, other, oid)
                )
                if not ok:
                    if mode != "both" or not (
                        R("ancestor", name, oid, other)
                        if d == "push"
                        else f.ancestor(name, oid, other)
                    ):
                        issues.append("保留目标端较新或分叉引用 " + key)
                    continue
            refs.append([key, other, oid])
        for path, val in src["stage"].items():
            if path in unsafe:
                continue
            if d != ff and ff and path in touched:
                continue
            if path in dst["stage"]:
                if val != dst["stage"][path]:
                    issues.append("暂存区冲突 " + path)
                    unsafe.add(path)
                continue
            stages[path] = val
        stashes = [x for x in src["stash"] if x not in dst["stash"]]
        archived = f.last(name) if d == "pull" else ("" if new else R("last", name))
        ident = f.stable({"files": src["meta"], "dirs": src["tree"]})
        for path, value in src["meta"].items():
            if value.startswith("!"):
                issues.append("Git 快照跳过 .git/" + path)
        gitops[d] = dict(
            refs=refs,
            stash=stashes,
            stage=stages,
            snapshot=ident != archived,
            ident=ident,
        )
    changes = [(d, p) for d, p in changes if p not in unsafe]
    remove = [(d, p) for d, p in remove if p not in unsafe]
    lines = [
        name + "    " + LABEL[mode],
        "Mac   ~/zeus/" + rel,
        "Ubuntu   ~/zeus/" + name,
    ]
    if u[0]:
        lines.append(
            "Mac "
            + u[0]
            + " "
            + (u[1][:8] or "新建")
            + "   /   Ubuntu "
            + v[0]
            + " "
            + (v[1][:8] or "新建")
        )
        lines.append(
            "同步 Git 历史并保存 .git 快照。两端的 origin 地址、配置和钩子保持独立。"
        )
    lines.append("包括隐藏和忽略文件，可能有密钥、.env 和本地数据，请确认两端均可信。")
    if ff:
        if u[0] != v[0]:
            lines.append("目标将切换到 " + sides[ff][0]["ref"][0] + " 分支。")
        lines.append(
            "Git "
            + LABEL[ff]
            + "   快进 "
            + str(meta["count"])
            + " 个提交，涉及 "
            + str(len(touched))
            + " 个文件，含 "
            + str(len(deleted))
            + " 项已提交删除。"
        )
    more = []
    todo = bool(new or ff or changes or remove)
    for d in dirs:
        t = gitops.get(d)
        extra = sum(1 for k, p in changes if k == d and p not in touched)
        text = (
            LABEL[d]
            + "   工作区另有 "
            + str(extra)
            + " 个文件，新增目录 "
            + str(len(mk[d]))
        )
        if mk[d]:
            todo = True
        if t:
            text += (
                "\n引用 "
                + str(len(t["refs"]))
                + " · 暂存 "
                + str(len(t["stage"]))
                + " · stash "
                + str(len(t["stash"]))
                + " · "
                + ("更新 .git 快照" if t["snapshot"] else "快照无变化")
            )
            if t["snapshot"] or t["stage"] or t["refs"] or t["stash"]:
                todo = True
            more.extend(
                LABEL[d] + "  " + k + " → " + oid[:9] for k, _, oid in t["refs"]
            )
            more.extend(LABEL[d] + "  暂存 " + p for p in t["stage"])
        lines.append(text)
    if skipped:
        lines.append("保留另一端独有的 " + str(skipped) + " 个文件。")
    if remove:
        lines.append("将同步 " + str(len(remove)) + " 个 Git 跟踪的工作区删除。")
    if over:
        lines.append("目标有修改，先备份再覆盖 " + str(len(over)) + " 项。")
    if issues:
        lines += ["注意，跳过或保留 " + str(len(issues)) + " 项"] + issues[:10]
    if new:
        lines.append("新仓库导入分支与历史，默认不关联外部 Git 地址。")
    detail = (
        lines
        + [""]
        + ["目标有修改   " + p for p in over]
        + ["Git 删除  " + p for p in sorted(deleted)]
        + [LABEL[d] + " 删除  " + p for d, p in remove]
        + more
        + ["Git 更新  " + p for p in sorted(touched - deleted)]
        + [LABEL[d] + "   " + p for d, p in changes if p not in touched]
        + issues[10:]
    )
    total = len(detail)
    budget = 0
    for i, line in enumerate(detail):
        budget += len(dump(line).encode()) + 2
        if i >= 1799 or budget > 550000:
            detail = detail[:i] + [
                "列表较长，共 " + str(total) + " 行，仅展示前 " + str(i) + " 行。"
            ]
            break
    fingerprint = f.stable([mode, name, rel, m, n, base, changes, remove, gitops, meta])
    return locals()


def transfer(name, d, items):
    if not items:
        return []
    if d == "push":
        wire("in", name, items)
        f.outgoing(name, items, conn.stdin)
        return receive()
    wire("out", name, items)
    return f.incoming(name, items, conn.stdout)


def apply(q):
    name = q["name"]
    ff = q["ff"]
    u = q["u"]
    v = q["v"]
    a = q["a"]
    b = q["b"]
    if q["new"]:
        R("init", name, u[0])
    # Exchange both snapshots before changing any Git data on either side.
    for d, t in q["gitops"].items():
        src, dst = q["sides"][d]
        meta = src["meta"]
        if not t["snapshot"]:
            continue
        missing = set(
            R("missing", name, meta) if d == "push" else f.listMissing(name, meta)
        )
        items = []
        for rel, h in meta.items():
            if h not in missing:
                continue
            missing.discard(h)
            if h != dst["meta"].get(rel):
                items.append(["git", rel, h, None, src["msizes"][rel]])
        transfer(name, d, items)
        ident = (
            R("snapshot", name, meta, src["tree"], False)
            if d == "push"
            else f.snapshot(name, meta, src["tree"], False)
        )
        if ident != t["ident"]:
            raise ValueError("Git 元数据快照校验失败")
    for d, t in q["gitops"].items():
        src, dst = q["sides"][d]
        if t["snapshot"] or t["refs"] or t["stage"] or t["stash"] or ff == d:
            if d == "push":
                R("snapshot", name, src["meta"], src["tree"], True)
            else:
                f.snapshot(name, src["meta"], src["tree"], True)
    if ff:
        if ff == "push":
            R("checkout", name, v, u)
        else:
            f.checkout(name, u, v)
        if f.head(name) != R("head", name):
            raise ValueError("Git 版本已变化，请重新预览")
        if ff == "push":
            b = R("scan", name)
        else:
            a = f.scan(name)
    if q["new"]:
        q["reg"][name] = q["rel"]
        put(REG, q["reg"])
    counts = dict(push=0, pull=0)
    blocked = []
    for d in q["dirs"]:
        if q["mk"][d]:
            if d == "push":
                R("mkdirs", name, q["mk"][d])
            else:
                f.mkdirs(name, q["mk"][d])
        src, dst = q["sides"][d]
        x, y = (a, b) if d == "push" else (b, a)
        items = []
        for k, p in q["changes"]:
            if k != d or x.get(p) == y.get(p):
                continue
            if p not in q["touched"] and y.get(p) != dst["files"].get(p):
                raise ValueError("目标文件已变化 " + p)
            items.append(["file", p, x[p], y.get(p), src["sizes"].get(p, 0)])
        errors = transfer(name, d, items)
        blocked.extend(errors)
        counts[d] = len(items) - len(errors)
        for k, p in q["remove"]:
            if k != d or not y.get(p):
                continue
            if d == "push":
                R("erase", name, p, y[p])
            else:
                f.eraseTracked(name, p, y[p])
        t = q["gitops"].get(d)
        if t and (t["refs"] or t["stash"] or t["stage"]):
            params = [
                name,
                u if ff == "push" else v if ff == "pull" else u,
                t["refs"],
                t["stash"],
                t["stage"] if not errors else {},
                dst["stage"],
            ]
            if d == "push":
                R("advance", *params)
            else:
                f.advance(*params)
    a = f.scan(name)
    b = R("scan", name)
    for d, p in q["changes"] + q["remove"]:
        if a.get(p) != b.get(p):
            blocked.append("内容仍有差异 " + p)
    base = q["base"]
    for p in set(a) | set(b) | set(base):
        if a.get(p) == b.get(p):
            if p not in a:
                base.pop(p, None)
            elif not a[p].startswith("!"):
                base[p] = a[p]
    put(q["basefile"], base)
    problems = q["issues"] + blocked
    result = [
        name,
        "Mac → Ubuntu   " + str(counts["push"]) + " 个工作区文件",
        "Ubuntu → Mac   " + str(counts["pull"]) + " 个工作区文件",
    ]
    if q["gitops"]:
        now = f.head(name)
        if now != R("head", name):
            raise ValueError("两端 HEAD 不一致，请检查工作区")
        result.append("Git   " + now[0] + "  " + now[1][:10] + "   两端提交一致")
        for d, t in q["gitops"].items():
            result.append(
                LABEL[d]
                + "   引用 "
                + str(len(t["refs"]))
                + " · 暂存 "
                + str(len(t["stage"]) if not blocked else "请核对")
                + " · stash "
                + str(len(t["stash"]))
            )
    if problems:
        result += ["跳过或待核对 " + str(len(problems)) + " 项"] + problems[:8]
    if q["new"]:
        result.append("已添加到「打开工程」与「工程同步」。")
    emit(
        "同步完成，部分跳过" if problems else "同步完成",
        "\n".join(result),
        added=name if q["new"] else "",
    )


def main(args):
    if not args or args[0] == "list":
        print(REG.read_text())
        return
    global conn
    conn = subprocess.Popen(
        [
            "/usr/bin/ssh",
            *(
                ["-F", os.environ["ZEUS_SSH_CONFIG"]]
                if "ZEUS_SSH_CONFIG" in os.environ
                else []
            ),
            "-T",
            "-oBatchMode=yes",
            "-oConnectTimeout=8",
            "-oStrictHostKeyChecking=yes",
            "-oClearAllForwardings=yes",
            "-oControlMaster=no",
            os.environ["ZEUS_HOST"],
            "python3 -u ~/.local/share/zeus-remote/sync/files14.py",
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    )
    if args[0] == "bind":
        planning("bind", args[1])
    elif args[0] == "preview":
        q = planning(args[1], args[2])
        token = uuid.uuid4().hex
        needed = q["todo"]
        if needed:
            put(PL / token, [time.time(), args[1], args[2], q["fingerprint"]])
        title = (
            "确认同步"
            if needed
            else ("有跳过项" if q["issues"] else "没有待传输的改动")
        )
        emit(title, "\n".join(q["detail"]), token=token if needed else "")
    elif args[0] == "apply":
        token = args[1]
        if not re.fullmatch("[a-f0-9]{32}", token):
            raise ValueError("预览失效")
        path = PL / token
        created, mode, project, expected = json.loads(path.read_text())
        path.unlink()
        if time.time() - created > 600:
            raise ValueError("预览已超过 10 分钟，请重新选择工程。")
        q = planning(mode, project)
        if expected != q["fingerprint"]:
            raise ValueError("预览后文件有变化，请重新预览。")
        apply(q)
    else:
        raise ValueError("操作无效")


conn = None
try:
    lock = (BASE / "sync.lock").open("a")
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    for p in PL.iterdir():
        if p.is_file() and time.time() - p.stat().st_mtime > 600:
            p.unlink()
    main(sys.argv[1:])
except Exception as e:
    if isinstance(e, subprocess.CalledProcessError):
        e = ValueError("Git 操作未完成，请检查目标是否有未提交的改动或分支分叉。")
    message = "有同步任务正在执行。" if isinstance(e, BlockingIOError) else str(e)
    emit(
        "同步未完成", message[:410] + "\n请检查两端目录与 Git 状态后重试。", error=True
    )
finally:
    if conn:
        try:
            conn.stdin.close()
            conn.wait(timeout=4)
        except Exception:
            conn.kill()
