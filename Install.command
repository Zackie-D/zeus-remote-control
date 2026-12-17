#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
if ! xcode-select -p >/dev/null 2>&1; then
    echo '需要 Apple Command Line Tools，安装完成后请重新打开此文件。'
    xcode-select --install
    exit 1
fi
if ! /usr/bin/python3 -c 'import sys; assert sys.version_info >= (3,9)'; then
    echo '请更新 Apple Command Line Tools 以提供 Python 3.9 或更新版本。'
    exit 1
fi
bash scripts/build.sh local
bash scripts/install.sh "build/local/Zeus Remote.app"
