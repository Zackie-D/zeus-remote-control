#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p build
for f in Install.command scripts/*.sh resources/packages.sh remote/*.sh remote/bin/* remote/examples/docker/*.sh; do bash -n "$f"; done
for f in remote/tools.zsh remote/zsh/.zshrc; do zsh -n "$f"; done
/usr/bin/python3 -B -m unittest discover -s tests -p 'test_*.py' -v
swiftc -swift-version 5 src/Host.swift tests/Profiles.swift -o build/profiles-test
build/profiles-test
bash scripts/build.sh test
/usr/bin/python3 - <<'PY'
import os, subprocess, tempfile, time
from pathlib import Path
for state in ("connected", "cleaning"):
    with tempfile.TemporaryDirectory() as tmp:
        subprocess.run(["build/test/Zeus Remote.app/Contents/MacOS/Zeus"],
                       env=dict(os.environ, ZEUS_QUIT_TEST=state, ZEUS_QUIT_DIR=tmp),
                       check=True, timeout=9)
        elapsed = time.time() - float((Path(tmp) / "start").read_text())
        restored = Path(tmp) / "restored"
        foreground_cleanup = restored.exists()
        deadline = time.monotonic() + 4
        while not restored.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        assert restored.exists(), "proxy helper did not finish after quit"
        assert not foreground_cleanup and elapsed < 1, f"quit waited for proxy cleanup ({elapsed:.3f}s)"
        print("PASS", state, "AppKit quit in", round(elapsed, 3), "s, cleanup completed in background", flush=True)
PY
