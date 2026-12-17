"""Per-file comparison and reversible updates inside the selected Zeus work trees."""

import os, sys, time, stat, json, hashlib, shutil, tempfile, subprocess
from pathlib import Path

HOME = Path.home()
BUNDLE = Path(__file__).resolve().parent
HERE = Path(os.environ.get("ZEUS_STATE", BUNDLE))
MAC = sys.platform == "darwin"
ROOTS = {}
HISTORY = (HERE if MAC else HOME / ".local/share/zeus-remote/backups") / "history"
C = {}


def root(repo):
    p = ROOTS[repo]
    if (
        not p.is_dir()
        or p.is_symlink()
        or (HOME / "zeus").resolve() not in p.resolve().parents
    ):
        raise ValueError("项目目录不可用")
    return p


def git(base, *args, strict=True, **kw):
    env = dict(
        os.environ,
        GIT_TERMINAL_PROMPT="0",
        GIT_OPTIONAL_LOCKS="0",
        GIT_LFS_SKIP_SMUDGE="1",
    )
    return subprocess.run(
        [
            "/usr/bin/git",
            "-C",
            str(base),
            "-c",
            "core.hooksPath=/dev/null",
            "-c",
            "gc.auto=0",
            *args,
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=strict,
        env=env,
        timeout=180,
        **kw,
    )


def head(repo):
    path = root(repo)
    g = path / ".git"
    if not g.exists() and not g.is_symlink():
        return ["", ""]
    if g.is_symlink() or not g.is_dir():
        raise ValueError("请使用独立 Git 工作目录")
    if any(
        (g / f).exists()
        for f in [
            "index.lock",
            "HEAD.lock",
            "MERGE_HEAD",
            "rebase-apply",
            "rebase-merge",
            "CHERRY_PICK_HEAD",
            "REVERT_HEAD",
            "BISECT_LOG",
        ]
    ):
        raise ValueError("Git 操作中，稍后重试")
    branch = (
        git(path, "symbolic-ref", "-q", "--short", "HEAD", strict=False)
        .stdout.decode()
        .strip()
    )
    if not branch:
        raise ValueError("HEAD 分离，已暂停该工程")
    sha = (
        git(path, "rev-parse", "--verify", "-q", "HEAD", strict=False)
        .stdout.decode()
        .strip()
    )
    return [branch, sha]


def dirty(repo):
    return bool(
        git(
            root(repo),
            "status",
            "--porcelain=v1",
            "--untracked-files=no",
            "--ignore-submodules=none",
        ).stdout.strip()
    )


def initialize(repo, branch):
    path = ROOTS[repo]
    if path.exists() or path.is_symlink():
        raise ValueError("Ubuntu 已有同名目录，已保留原目录")
    path.mkdir(mode=0o700)
    if branch:
        git(path, "init", "--quiet", "-b", branch)
    return True


def select(name):
    if (
        not name
        or name.startswith((".", "-"))
        or "/" in name
        or not all(c.isprintable() for c in name)
    ):
        raise ValueError("目录名称不支持")
    ROOTS[name] = HOME / "zeus" / name
    return True


def manifest(repo, old, ref):
    d = root(repo)
    if head(repo) != ref:
        raise ValueError("分支已变更，请再次预览")
    if old:
        if git(d, "merge-base", "--is-ancestor", old, ref[1], strict=False).returncode:
            return None
        count = int(git(d, "rev-list", "--count", old + ".." + ref[1]).stdout)
        changed = git(
            d, "diff", "--no-renames", "--name-only", "-z", old, ref[1]
        ).stdout
        removed = git(
            d,
            "diff",
            "--no-renames",
            "--name-only",
            "--diff-filter=D",
            "-z",
            old,
            ref[1],
        ).stdout
    else:
        count = int(git(d, "rev-list", "--count", ref[1]).stdout)
        changed = git(d, "ls-tree", "-rz", "--name-only", ref[1]).stdout
        removed = b""
    return {
        "count": count,
        "changed": changed.decode().split("\0")[:-1],
        "removed": removed.decode().split("\0")[:-1],
    }


# Every regular file in the working tree is considered, including ignored and dot files.
import re, uuid, posixpath


def validrel(s):
    return (
        isinstance(s, str)
        and bool(s)
        and "\0" not in s
        and all(
            part not in ("", ".", "..") and part.casefold() != ".git"
            for part in s.split("/")
        )
    )


def location(repo, rel, leaf=False):
    if not validrel(rel):
        raise ValueError("路径不安全")
    p = root(repo)
    for part in rel.split("/")[:-1]:
        p = p / part
        if p.is_symlink():
            raise ValueError("上级是链接")
    p = p / rel.split("/")[-1]
    if p.is_symlink() and not leaf:
        raise ValueError("目标是链接")
    return p


def guard(paths):
    if not MAC or not paths:
        return {}
    raw = subprocess.check_output(
        [str(Path(os.environ.get("ZEUS_INSPECTOR", BUNDLE / "inspect-source")))],
        input=b"".join(os.fsencode(str(p)) + b"\0" for p in paths),
        timeout=120,
    )
    results = raw.decode("ascii").splitlines()
    if len(results) != len(paths):
        raise ValueError("文件检查失败")
    return dict(zip(paths, results))


def fingerprint(path, s, checks):
    if not stat.S_ISREG(s.st_mode):
        return "!特殊文件"
    if MAC and checks.get(path) != str(s.st_size):
        return "!受保护或格式不一致"
    dig = hashlib.sha256()
    with path.open("rb") as fp:
        if fp.read(5) == b"%TSD-":
            return "!受保护文件"
        fp.seek(0)
        for buf in iter(lambda: fp.read(1024 * 1024), b""):
            dig.update(buf)
    return dig.hexdigest() + ("x" if s.st_mode & 0o111 else "-")


def linkvalue(rel, target):
    t = posixpath.normpath(posixpath.join(posixpath.dirname(rel), target))
    if (
        not target
        or posixpath.isabs(target)
        or t == ".."
        or t.startswith("../")
        or ".git" in t.casefold().split("/")
    ):
        return "!外部或不安全的链接"
    return "@" + target


def inventory(repo, meta=False):
    base = root(repo) / ".git" if meta else root(repo)
    out = {}
    jobs = []
    folders = []
    sizes = {}
    if not base.exists():
        return out, folders, sizes

    def visit(folder, pre):
        for e in os.scandir(folder):
            rel = pre + e.name
            if e.name.casefold() == ".git":
                if pre:
                    raise ValueError("发现嵌套仓库，请单独处理 " + pre)
                continue
            if meta and e.name.endswith(".lock"):
                raise ValueError("仓库内有 Git 锁，请稍后重试")
            if e.is_symlink():
                out[rel] = (
                    "!Git 内部链接" if meta else linkvalue(rel, os.readlink(e.path))
                )
            elif e.is_dir(follow_symlinks=False):
                folders.append(rel)
                visit(e.path, rel + "/")
            else:
                s = e.stat(follow_symlinks=False)
                k = (
                    s.st_dev,
                    s.st_ino,
                    s.st_mode,
                    s.st_mtime_ns,
                    s.st_ctime_ns,
                    s.st_size,
                )
                path = Path(e.path)
                sizes[rel] = s.st_size
                if path in C and C[path][0] == k:
                    out[rel] = C[path][1]
                else:
                    jobs.append((rel, path, k, s))

    visit(base, "")
    checks = guard([item[1] for item in jobs if stat.S_ISREG(item[-1].st_mode)])
    for rel, p, k, s in jobs:
        out[rel] = fingerprint(p, s, checks)
        C[p] = (k, out[rel])
    return out, sorted(folders), sizes


def scan(repo):
    return inventory(repo)[0]


def signature(p, rel):
    try:
        s = p.lstat()
    except FileNotFoundError:
        return None
    if stat.S_ISLNK(s.st_mode):
        return linkvalue(rel, os.readlink(p))
    if not stat.S_ISREG(s.st_mode):
        return "!特殊文件"
    return fingerprint(p, s, guard([p]))


def mkdirs(repo, paths):
    for rel in sorted(paths):
        p = location(repo, rel)
        p.mkdir(parents=True, exist_ok=True)
    return True


def keep(repo, rel, p, was):
    d = HISTORY / repo / time.strftime("%Y-%m-%d")
    d.mkdir(parents=True, exist_ok=True)
    key = hashlib.sha256(was.encode()).hexdigest()
    backup = d / key
    if not backup.exists():
        if was.startswith("@"):
            backup.write_text(was[1:])
        else:
            shutil.copy2(p, backup)
            if signature(backup, rel) != was:
                backup.unlink()
                raise ValueError("备份校验失败")
    with (HISTORY / "index.jsonl").open("a") as fp:
        fp.write(
            json.dumps([time.time(), repo, rel, str(backup.relative_to(HISTORY)), was])
            + "\n"
        )


def writefile(repo, rel, was, now, src):
    path = location(repo, rel, True)
    if not now or now.startswith("!") or (was and was.startswith("!")):
        raise ValueError("禁止传输")
    if signature(path, rel) != was:
        raise ValueError("目标已经变化 " + rel)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.parent / (".zeus-tmp-" + uuid.uuid4().hex + path.suffix)
    try:
        if now.startswith("@"):
            if linkvalue(rel, now[1:]) != now:
                raise ValueError("不安全链接")
            os.symlink(now[1:], tmp)
        else:
            with tmp.open("xb") as dest:
                shutil.copyfileobj(src, dest, 1024 * 1024)
                os.fchmod(dest.fileno(), 0o700 if now.endswith("x") else 0o600)
        if signature(tmp, rel) != now:
            raise ValueError("写入校验失败 " + rel)
        if was:
            keep(repo, rel, path, was)
        if signature(path, rel) != was:
            raise ValueError("写入前目标已变化")
        if not was:
            os.link(tmp, path, follow_symlinks=False)
        else:
            os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def eraseTracked(repo, rel, was):
    path = location(repo, rel, True)
    if not was or was.startswith("!") or signature(path, rel) != was:
        raise ValueError("删除前目标变化")
    keep(repo, rel, path, was)
    if signature(path, rel) != was:
        raise ValueError("删除前目标变化")
    path.unlink()
    return True


def objpath(repo, key):
    if not re.fullmatch("[0-9a-f]{64}[-x]", key):
        raise ValueError("文件摘要无效")
    return HERE / "git-snapshots" / repo / "blobs" / key[:2] / key


def stable(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True).encode()).hexdigest()


def listMissing(repo, items):
    ids = set()
    for k in items.values():
        if not k.startswith("!") and not objpath(repo, k).is_file():
            ids.add(k)
    return sorted(ids)


def refsData(repo):
    d = root(repo)
    refs = {}
    for line in (
        git(d, "for-each-ref", "--format=%(refname) %(objectname) %(symref)")
        .stdout.decode()
        .splitlines()
    ):
        k, h, sym = line.split(" ", 2)
        if not sym and k.startswith(
            ("refs/heads/", "refs/tags/", "refs/notes/", "refs/remotes/")
        ):
            refs[k] = h
    stashes = git(d, "stash", "list", "--format=%H").stdout.decode().splitlines()
    stage = {}
    lines = git(
        d,
        "diff",
        "--cached",
        "--no-renames",
        "--raw",
        "-z",
        "--no-abbrev",
        "--no-ext-diff",
        "--no-textconv",
    ).stdout.split(b"\0")
    for i in range(0, len(lines) - 1, 2):
        row = lines[i].decode().split()
        path = lines[i + 1].decode()
        if row[-1] == "U" or not validrel(path):
            raise ValueError("暂存区存在冲突或不安全的路径")
        stage[path] = [row[1], row[3]]
    deleted = git(d, "ls-files", "--deleted", "-z").stdout.decode().split("\0")[:-1]
    return refs, stashes, stage, deleted


def info(repo):
    ref = head(repo)
    files, dirs, sizes = inventory(repo)
    meta, tree, msizes = inventory(repo, True)
    if ref[0]:
        d = root(repo)
        if (
            git(d, "rev-parse", "--is-shallow-repository").stdout.strip() == b"true"
            or (d / ".git/objects/info/alternates").exists()
            or (d / ".git/worktrees").exists()
        ):
            raise ValueError(
                "请使用完整、独立的 Git 仓库，当前不支持浅克隆、共享对象库或关联工作树。"
            )
        if git(d, "rev-parse", "--show-object-format").stdout.strip() != b"sha1":
            raise ValueError("目前仅支持 SHA-1 格式的 Git 仓库。")
        refs, stash, stage, deleted = refsData(repo)
    else:
        refs, stash, stage, deleted = {}, [], {}, []
    return dict(
        ref=ref,
        files=files,
        dirs=dirs,
        sizes=sizes,
        meta=meta,
        tree=tree,
        msizes=msizes,
        refs=refs,
        stash=stash,
        stage=stage,
        deleted=deleted,
    )


def outgoing(repo, items, stream):
    for kind, rel, expected, _, size in items:
        p = root(repo) / ".git" / rel if kind == "git" else location(repo, rel, True)
        if (
            not validrel(rel)
            or expected.startswith("!")
            or (
                kind == "git"
                and not p.resolve().is_relative_to((root(repo) / ".git").resolve())
            )
        ):
            raise ValueError("不安全文件")
        if signature(p, rel) != expected:
            raise ValueError("源文件已变化 " + rel)
        if expected.startswith("@"):
            continue
        left = size
        with p.open("rb") as fp:
            while left:
                b = fp.read(min(1048576, left))
                if not b:
                    raise IOError("源文件已缩短")
                stream.write(b)
                left -= len(b)
    stream.flush()


def incoming(repo, items, stream):
    errors = []
    for kind, rel, expected, old, size in items:
        if (
            not validrel(rel)
            or not isinstance(size, int)
            or size < 0
            or expected.startswith("!")
        ):
            raise ValueError("无效传输")
        with tempfile.SpooledTemporaryFile(max_size=2 * 1024 * 1024, dir=HERE) as tmp:
            h = hashlib.sha256()
            left = size
            while left:
                b = stream.read(min(1048576, left))
                if not b:
                    raise EOFError("连接中断")
                if left == size and b.startswith(b"%TSD-"):
                    raise ValueError("无法直接读取的受保护文件")
                h.update(b)
                tmp.write(b)
                left -= len(b)
            if not expected.startswith("@") and h.hexdigest() != expected[:-1]:
                raise ValueError("内容摘要不符")
            tmp.seek(0)
            if kind == "git":
                p = objpath(repo, expected)
                p.parent.mkdir(exist_ok=True, parents=True)
                temp = p.with_suffix("." + uuid.uuid4().hex)
                with temp.open("xb") as out:
                    shutil.copyfileobj(tmp, out, 1024 * 1024)
                os.replace(temp, p)
            else:
                try:
                    writefile(repo, rel, old, expected, tmp)
                except (OSError, ValueError) as e:
                    errors.append(rel + " " + str(e)[:130])
    return errors


def snap(repo):
    return HERE / "git-snapshots" / repo


def last(repo):
    p = snap(repo) / "latest"
    return p.read_text() if p.is_file() else ""


def snapshot(repo, meta, folders, live):
    # Store all Git files privately. Never execute imported hooks, configuration, or filters.
    d = snap(repo)
    d.mkdir(parents=True, exist_ok=True)
    base = root(repo) / ".git"
    catalog = {"files": meta, "dirs": folders}
    key = stable(catalog)
    for rel, expected in meta.items():
        if expected.startswith("!"):
            continue
        if not validrel(rel):
            raise ValueError("Git 文件路径异常")
        obj = objpath(repo, expected)
        if not obj.is_file():
            src = base / rel
            if (
                not src.is_file()
                or not src.resolve().is_relative_to(base.resolve())
                or signature(src, rel) != expected
            ):
                raise ValueError("Git 元数据变动，请重新预览 " + rel)
            obj.parent.mkdir(parents=True, exist_ok=True)
            tmp = obj.with_suffix("." + uuid.uuid4().hex)
            with src.open("rb") as a, tmp.open("xb") as b:
                shutil.copyfileobj(a, b, 1048576)
            os.replace(tmp, obj)
        if signature(obj, rel)[:-1] != expected[:-1]:
            raise ValueError("Git 快照内容校验失败 " + rel)

    def save(p, data):
        tmp = p.with_suffix(".tmp-" + uuid.uuid4().hex)
        tmp.write_text(data)
        os.replace(tmp, p)

    save(d / (key + ".json"), json.dumps(catalog, sort_keys=True))
    save(d / "latest", key)
    # Only immutable Git objects, pack files, indexes and LFS objects enter the live store.
    if live:
        for rel in sorted(meta, key=lambda p: p.endswith(".idx")):
            if not re.fullmatch(
                r"(?:objects/(?:[a-f0-9]{2}/[a-f0-9]{38}|pack/pack-[a-f0-9]{40}\.(?:pack|idx))|lfs/objects/[0-9a-f]{2}/[0-9a-f]{2}/[0-9a-f]{64})",
                rel,
            ):
                continue
            dst = base / rel
            if dst.exists():
                continue
            if meta[rel].startswith("!"):
                raise ValueError("受保护的 Git 对象，未更新引用")
            if not dst.resolve().is_relative_to(base.resolve()):
                raise ValueError("对象路径超出仓库")
            dst.parent.mkdir(parents=True, exist_ok=True)
            tmp = dst.with_suffix(".tmp-" + uuid.uuid4().hex)
            try:
                shutil.copyfile(objpath(repo, meta[rel]), tmp)
                os.chmod(tmp, 0o444)
                os.link(tmp, dst)
            finally:
                tmp.unlink(missing_ok=True)
    return key


def switchdiff(repo, old, tip):
    d = root(repo)
    if git(d, "cat-file", "-e", old, strict=False).returncode:
        return None

    def names(*flags):
        return (
            git(d, "diff", "--no-renames", "--name-only", "-z", *flags, old, tip[1])
            .stdout.decode()
            .split("\0")[:-1]
        )

    return dict(changed=names(), removed=names("--diff-filter=D"))


def ancestor(repo, old, new):
    return (
        git(
            root(repo), "merge-base", "--is-ancestor", old, new, strict=False
        ).returncode
        == 0
    )


def checkout(repo, old, ref):
    d = root(repo)
    if head(repo) != old or dirty(repo):
        raise ValueError("目标分支或暂存区变化，请重新预览")
    if old[0] != ref[0]:
        key = "refs/heads/" + ref[0]
        refs = refsData(repo)[0]
        if key in refs:
            if not ancestor(repo, refs[key], ref[1]):
                raise ValueError("目标分支分叉，未切换")
            git(d, "switch", "--no-overwrite-ignore", "--no-recurse-submodules", ref[0])
        else:
            git(
                d,
                "switch",
                "--no-overwrite-ignore",
                "--no-recurse-submodules",
                "--no-track",
                "-c",
                ref[0],
                ref[1],
            )
    if head(repo)[1] != ref[1]:
        git(d, "merge", "--ff-only", "--no-edit", "--no-overwrite-ignore", ref[1])
    if head(repo) != ref:
        raise ValueError("HEAD 校验失败")
    return True


def advance(repo, expected, updates, stashes, stage, stageOld):
    d = root(repo)
    if head(repo) != expected:
        raise ValueError("分支已变化")
    refs, current, before, _ = refsData(repo)
    batch = []
    issues = []
    for k, old, new in updates:
        if (
            not k.startswith(
                ("refs/heads/", "refs/tags/", "refs/remotes/", "refs/notes/")
            )
            or git(d, "check-ref-format", k, strict=False).returncode
        ):
            raise ValueError("非法引用")
        if (
            k == "refs/heads/" + expected[0]
            or refs.get(k) != old
            or (old and not ancestor(repo, old, new))
        ):
            raise ValueError("引用已变化或分叉 " + k)
        if not re.fullmatch("[0-9a-f]{40}", new):
            raise ValueError("对象 ID 无效")
        batch.append("update " + k + " " + new + " " + (old or "0" * 40) + "\n")
    if batch:
        git(
            d,
            "update-ref",
            "--no-deref",
            "-m",
            "Zeus sync",
            "--stdin",
            input="".join(batch).encode(),
        )
    for oid in reversed(stashes):
        if oid not in current:
            text = (
                git(d, "show", "-s", "--format=%s", oid)
                .stdout.decode(errors="replace")
                .strip()
            )
            git(d, "stash", "store", "-m", text, oid)
    if stage:
        records = bytearray()
        for path, value in stage.items():
            if not validrel(path) or before.get(path) != stageOld.get(path):
                raise ValueError("暂存区变动 " + path)
            mode, oid = value
            if mode not in [
                "100644",
                "100755",
                "120000",
                "000000",
                "160000",
            ] or not re.fullmatch("[0-9a-f]{40}", oid):
                raise ValueError("无效的暂存区记录")
            if mode not in ["000000", "160000"]:
                git(d, "cat-file", "-e", oid)
            records.extend((mode + " " + oid + "\t" + path + "\0").encode())
        git(d, "update-index", "-z", "--index-info", input=bytes(records))
    actual, hist, after, _ = refsData(repo)
    if (
        any(actual.get(k) != h for k, _, h in updates)
        or set(stashes) - set(hist)
        or any(after.get(k) != v for k, v in stage.items())
    ):
        raise ValueError("Git 记录校验失败")
    return True


def rpc():
    os.umask(0o077)
    stream = sys.stdin.buffer
    funcs = {
        "select": select,
        "exists": lambda name: ROOTS[name].exists() or ROOTS[name].is_symlink(),
        "init": initialize,
        "info": info,
        "scan": scan,
        "head": head,
        "manifest": manifest,
        "dirty": dirty,
        "last": last,
        "missing": listMissing,
        "snapshot": snapshot,
        "checkout": checkout,
        "advance": advance,
        "ancestor": ancestor,
        "switchdiff": switchdiff,
        "mkdirs": mkdirs,
        "erase": eraseTracked,
    }
    while True:
        line = stream.readline()
        if not line:
            break
        action = ""
        try:
            action, *args = json.loads(line)
            if action == "out":
                outgoing(*args, sys.stdout.buffer)
                continue
            if action == "in":
                value = incoming(*args, stream)
            else:
                value = funcs[action](*args)
            out = {"value": value}
        except subprocess.CalledProcessError as e:
            out = {"error": "Git 操作中止。" + e.stderr.decode(errors="replace")[-200:]}
        except Exception as e:
            out = {"error": str(e)[:190]}
        if action == "out":
            break
        print(json.dumps(out, separators=(",", ":")), flush=True)
        if action == "in" and "error" in out:
            break


if __name__ == "__main__":
    rpc()
