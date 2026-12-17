import json, os, subprocess, tempfile, uuid, shutil, shlex
from pathlib import Path

os.umask(0o077)
os.chdir(Path(__file__).resolve().parent)
if not (Path.home() / "zeus").is_dir():
    raise SystemExit("请先创建 ~/zeus")
for key in ["ZEUS_STATE", "ZEUS_INSPECTOR"]:
    os.environ.pop(key, None)
name = "ZeusTest" + uuid.uuid4().hex[:12]
w = Path.home() / "zeus" / name
ssh = [
    "/usr/bin/ssh",
    "-oBatchMode=yes",
    "-oClearAllForwardings=yes",
    *(["-F", os.environ["ZEUS_SSH_CONFIG"]] if "ZEUS_SSH_CONFIG" in os.environ else []),
    os.environ["ZEUS_HOST"],
]


def remote(cmd):
    return subprocess.check_output(
        ssh + ["set -e; cd ~/zeus/" + name + "; " + cmd], text=True
    ).strip()


def git(*args):
    return subprocess.check_output(
        [
            "/usr/bin/git",
            "-C",
            str(w),
            "-c",
            "user.name=ZeusTest",
            "-c",
            "user.email=zeus@localhost",
            "-c",
            "core.hooksPath=/dev/null",
            "-c",
            "commit.gpgsign=false",
            "-c",
            "tag.gpgsign=false",
            *map(str, args),
        ],
        text=True,
    ).strip()


def call(*a, fail=False):
    value = json.loads(
        subprocess.check_output(
            ["/usr/bin/python3", str(b / "client.py"), *a], timeout=90
        )
    )
    print(value["title"], value["body"][:850], flush=True)
    assert bool(value.get("error")) == fail
    return value


def run(mode):
    plan = call("preview", mode, str(w) if mode == "new" else name)
    result = call("apply", plan["token"])
    assert result["title"] == "同步完成"


subprocess.check_call(ssh + ["test ! -e ~/zeus/" + name])
with tempfile.TemporaryDirectory(dir=Path.cwd()) as t:
    b = Path(t)
    for f in ("client.py", "zeusfiles14.py"):
        shutil.copyfile(Path("../sync") / f, b / f)
    subprocess.run(
        [
            "/usr/bin/cc",
            "-Os",
            "../sync/inspect-source.c",
            "-o",
            str(b / "inspect-source"),
        ],
        check=True,
    )
    for d in ["plans", "bases"]:
        (b / d).mkdir()
    (b / "projects.json").write_text("{}")
    w.mkdir()
    print(name, flush=True)
    try:
        git("init", "-q", "-b", "main")
        git("init", "-q", "--bare", b / "bare")
        (w / "readme.md").write_text("first")
        (w / "drop.txt").write_text("tracked")
        (w / ".gitignore").write_text(".env\n.history/\n")
        git("add", ".")
        git("commit", "-qm", "first")
        git("branch", "side")
        git("tag", "tag1")
        git("remote", "add", "origin", b / "bare")
        git("push", "-qu", "origin", "main")
        (w / "stash.md").write_text("stash")
        git("stash", "push", "-u", "-m", "secret stash")
        git("gc", "--quiet")
        (w / ".env").write_text("demo")
        (w / ".history").mkdir()
        (w / ".history" / ".file").write_bytes(b"A" * 2300000)
        (w / ".vscode").mkdir()
        (w / "hello").write_text("test")
        (w / "hello").chmod(0o700)
        os.symlink("hello", w / "link")
        run("new")
        assert (
            remote(
                "test -x hello && test -d .vscode && test -L link && test $(wc -c < .history/.file) -eq 2300000 && git fsck --connectivity-only >/dev/null && git rev-parse side tag1 refs/stash && cat .env"
            )
            == git("rev-parse", "side", "tag1", "refs/stash") + "\ndemo"
        )
        remote(
            "git switch -q -c feature; echo second >> readme.md; git rm -q drop.txt; git -c user.name=ZeusTest -c user.email=zeus@localhost -c commit.gpgsign=false commit -qam second; git branch side2; git tag tag2; echo stash > other; git -c user.name=ZeusTest -c user.email=zeus@localhost stash push -qu -m other; printf staged > staged.txt; git add staged.txt; printf working > staged.txt; ln -s readme.md link2; printf remote > .env"
        )
        run("pull")
        assert git("branch", "--show-current") == "feature"
        assert (
            git("show", ":staged.txt") == "staged"
            and (w / "staged.txt").read_text() == "working"
        )
        assert (
            (w / ".env").read_text() == "remote"
            and (w / "link2").is_symlink()
            and not (w / "drop.txt").exists()
        )
        assert git("rev-parse", "side2", "tag2", "refs/stash") == remote(
            "git rev-parse side2 tag2 refs/stash"
        )
        assert git("stash", "list", "--format=%H") == remote(
            "git stash list --format=%H"
        )
        assert git("remote", "get-url", "origin") == str(b / "bare")
        git("fsck", "--connectivity-only")
        git("push", "-q", "origin", "HEAD:refs/heads/feature")
        assert git(
            "--git-dir=" + str(b / "bare"), "rev-parse", "refs/heads/feature"
        ) == remote("git rev-parse HEAD")
        print("MAC LOCAL PUSH PASSED", flush=True)
        # The first Mac edit after a pull, then a same-branch fast-forward on Ubuntu.
        remote("git restore --staged staged.txt")
        git("restore", "--staged", "staged.txt")
        (w / "next.md").write_text("ready")
        git("add", "next.md")
        git("commit", "-qm", "third")
        if os.environ.get("ZEUS_TEST_LARGE") == "1":
            with (w / ".large").open("wb") as out:
                out.truncate(129 * 1024 * 1024)
        run("push")
        assert git("rev-parse", "HEAD") == remote("git rev-parse HEAD")
        if os.environ.get("ZEUS_TEST_LARGE") == "1":
            assert remote("stat -c %s .large") == str(129 * 1024 * 1024)
            print("129 MiB PASSED", flush=True)
        remote(
            "echo after >> next.md; git -c user.name=ZeusTest -c user.email=zeus@localhost commit -qam fourth"
        )
        run("both")
        assert git("rev-parse", "HEAD") == remote("git rev-parse HEAD")
        (w / ".mac").write_text("mac")
        remote("echo u > .u")
        plan = call("preview", "both", name)
        (w / ".stale").write_text("changed")
        assert "变化" in call("apply", plan["token"], fail=True)["body"]
        run("both")
        assert remote("cat .mac") == "mac" and (w / ".u").read_text().strip() == "u"
        (w / ".conflict").write_text("mac")
        remote("echo ubuntu > .conflict")
        q = call("preview", "both", name)
        assert "冲突 .conflict" in q["body"]
        if q["token"]:
            call("apply", q["token"])
        assert (
            remote("cat .conflict") == "ubuntu"
            and (w / ".conflict").read_text() == "mac"
        )
        git("commit", "--allow-empty", "-qm", "fork")
        remote(
            "git -c user.name=ZeusTest -c user.email=zeus@localhost commit --allow-empty -qm other"
        )
        assert "分叉" in call("preview", "both", name, fail=True)["body"]
        print("ALL CHECKS PASSED", flush=True)
    finally:
        shutil.rmtree(w)
        subprocess.run(
            ssh
            + [
                "python3 -c "
                + shlex.quote(
                    'from pathlib import Path; import shutil\nfor d in ("zeus",".local/share/zeus-remote/sync/git-snapshots",".local/share/zeus-remote/backups/history"):\n p=Path.home()/d/"'
                    + name
                    + '"\n if p.is_dir():shutil.rmtree(p)'
                )
            ],
            check=True,
        )
