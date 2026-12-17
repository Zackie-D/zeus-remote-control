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
"build/test/Zeus Remote.app/Contents/MacOS/Zeus"
